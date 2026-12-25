#!/usr/bin/env python3
"""Compare actual rendered ASL calls with actual HCL role grants, offline.

This is a source contract check, not IAM Simulation or a claim about SCPs,
boundaries, service propagation, or undocumented condition-key availability.
"""
import importlib.util
import json
from pathlib import Path

DEMO=Path(__file__).resolve().parents[1]

def require(value,message):
    if not value:raise ValueError(message)

def listify(value):
    return value if isinstance(value,list) else [value]

def calls(definition):
    result=set()
    for state in definition['States'].values():
        if state['Type']!='Task':continue
        fields=state['Resource'].split(':');service,operation=fields[-2:]
        service={'sfn':'states'}.get(service,service)
        if service=='dynamodb' and operation=='transactWriteItems':
            names={'Put':'PutItem','Update':'UpdateItem','Delete':'DeleteItem','ConditionCheck':'ConditionCheckItem'}
            for item in state['Arguments']['TransactItems']:
                require(len(item)==1,'Ambiguous transaction operation')
                result.add('dynamodb:'+names[next(iter(item))])
        else:result.add(service+':'+operation[0].upper()+operation[1:])
    return result

def verify(resources):
    role_calls={'runtime_orchestrator':set(),'runtime_eip_writer':set()}
    for key in ('day_open','ready_check','day_close','origin_guard','od_standby'):
        definition=json.loads(resources['aws_sfn_state_machine.runtime['+json.dumps(key)+']']['definition'])
        role='runtime_eip_writer' if key=='origin_guard' else 'runtime_orchestrator'
        role_calls[role]|=calls(definition)
        if key=='ready_check':require(all(a.startswith(('dynamodb:Get','scheduler:Get','ec2:Describe','rds:Describe','ecs:Describe','autoscaling:Describe')) for a in calls(definition)),'Ready-check acquired write behavior')
        if key!='origin_guard':require('ec2:AssociateAddress' not in calls(definition),'EIP writer escaped origin-guard')
    wildcard_reads={'autoscaling:DescribeAutoScalingGroups','ec2:DescribeInstances','ec2:DescribeAddresses','ec2:DescribeNetworkInterfaceAttribute','ecs:DescribeTaskDefinition','ssm:DescribeInstanceInformation','ssm:GetCommandInvocation'}
    report={}
    for role,required in role_calls.items():
        policy=json.loads(resources['aws_iam_role_policy.'+role]['policy'])
        grants=set()
        for statement in policy['Statement']:
            actions=set(listify(statement['Action']));grants|=actions
            require(statement['Effect']=='Allow' and not any('*' in a for a in actions),'Wildcard or unexpected action')
            scope=listify(statement['Resource'])
            if '*' in scope:require(actions<=wildcard_reads,'Resource-star write or scopeable action')
            if actions&{'dynamodb:PutItem','dynamodb:DeleteItem'}:
                keys=statement['Condition']['ForAllValues:StringLike']['dynamodb:LeadingKeys']
                require('mode' not in keys and 'maintenance' not in keys and 'standby-hold' not in keys,'Workflow can overwrite operator controls')
            if 'ssm:SendCommand' in actions:
                require(all('AWS-RunShellScript' not in x for x in scope),'Arbitrary shell document granted')
            if 'ec2:ModifyNetworkInterfaceAttribute' in actions:
                c=statement['Condition']
                require(c['StringEquals']['ec2:Attribute/AssociatePublicIpAddress']==['true','false'] and c['Null']['ec2:Attribute/AssociatePublicIpAddress']=='false','ENI attribute restriction changed')
            if 'ec2:AssociateAddress' in actions:
                require(role=='runtime_eip_writer','Another runtime role writes EIP')
                if any(x.endswith('instance/*') for x in scope):
                    c=statement['Condition']['StringEquals']
                    require(c['ec2:InstanceMarketType']=='spot' and c['ec2:InstanceProfile'].endswith(':instance-profile/ec-portfolio-demo-ecs-spot'),'Spot association scope broadened')
        require(grants==required,'Action/call mismatch '+role+': missing='+str(sorted(required-grants))+' unused='+str(sorted(grants-required)))
        report[role]={'calls':sorted(required),'grants':sorted(grants),'exact_action_set':True}
    event=json.loads(resources['aws_iam_role_policy.runtime_events']['policy'])
    require(len(event['Statement'])==1 and event['Statement'][0]['Action']=='states:StartExecution','Events role expanded')
    require(len(event['Statement'][0]['Resource'])==2,'Events target scope expanded')
    return {'status':'PASS','kind':'OFFLINE SOURCE CONTRACT','actual_aws_api_calls':0,'roles':report,
            'live_iam_simulation':'NOT RUN / NOT VERIFIED'}

def verify_grants(resources,grants,context):
    """P3-c0: the scheduler role starts exactly what the schedules target, and the alert topic accepts exactly
    the rules that target it. Both documents keep the legacy statements as they were."""
    role=json.loads(grants['aws_iam_role_policy.scheduler_runtime_control']['policy'])['Statement']
    require([s.get('Sid') for s in role]==['ControlDemoEc2','ControlDemoRds','StartRuntimeWorkflows'],'Scheduler statements changed')
    instance=context['aws_instance']['demo']['arn'];database=context['aws_db_instance']['demo']['arn']
    require(role[0]=={'Sid':'ControlDemoEc2','Effect':'Allow','Action':['ec2:StartInstances','ec2:StopInstances'],'Resource':instance},'Legacy EC2 statement changed')
    require(role[1]=={'Sid':'ControlDemoRds','Effect':'Allow','Action':['rds:StartDBInstance','rds:StopDBInstance'],'Resource':database},'Legacy RDS statement changed')
    start=role[2]
    targets=sorted(v['target'][0]['arn'] for k,v in resources.items() if k.startswith('aws_scheduler_schedule.runtime_orchestration['))
    require(len(targets)==4 and len(set(targets))==4,'Scheduled workflow targets')
    require(set(start)=={'Sid','Effect','Action','Resource'} and start['Effect']=='Allow' and start['Action']=='states:StartExecution','Scheduler start action')
    require(sorted(start['Resource'])==targets and not any('*' in r for r in start['Resource']),'Scheduler may start a workflow no schedule targets')
    require(not any(r.endswith(':ec-portfolio-demo-od-standby') for r in start['Resource']),'Scheduler may start od-standby')
    topic=context['aws_sns_topic']['alerts']['arn']
    rule_arn={v['name']:v['arn'] for v in context['aws_cloudwatch_event_rule'].values()}
    notifying=sorted(rule_arn[v['rule']] for k,v in resources.items() if k.startswith('aws_cloudwatch_event_target.') and v['arn']==topic)
    require(len(notifying)==2,'Rules that notify the topic')
    statements=json.loads(grants['aws_sns_topic_policy.alerts']['policy'])['Statement']
    require([s.get('Sid') for s in statements]==['AllowBudgetNotifications','AllowSchedulerAlarmNotifications','AllowRuntimeOrchestrationNotifications'],'Topic statements changed')
    require([s['Principal'] for s in statements[:2]]==[{'Service':'budgets.amazonaws.com'},{'Service':'cloudwatch.amazonaws.com'}],'Legacy topic principals changed')
    events=statements[2]
    require(events['Principal']=={'Service':'events.amazonaws.com'} and events['Action']=='sns:Publish' and events['Resource']==topic,'Events statement principal or action')
    require(events['Condition']['StringEquals']=={'aws:SourceAccount':context['data']['aws_caller_identity']['current']['account_id']},'Events statement account')
    require(sorted(events['Condition']['ArnEquals']['aws:SourceArn'])==notifying,'Events statement accepts a rule that does not notify the topic')
    return {'scheduler_start':targets,'topic_sources':notifying,'legacy_statements_unchanged':True}

def verify_release(resources):
    """The API release: its role holds exactly the calls of its definition, each on its one resource, and neither GitHub
    role can do more than its half: publish an image, or start the workflow and read how it ends."""
    prefix='arn:aws:%s:ap-northeast-1:000000000000:'
    statements=lambda address:{s['Sid']:s for s in json.loads(resources[address]['policy'])['Statement']}
    role=statements('aws_iam_role_policy.runtime_api_release')
    required=calls(json.loads(resources['aws_sfn_state_machine.api_release']['definition']))
    grants={a for s in role.values() for a in listify(s['Action'])}-{'iam:PassRole'}
    require(grants==required,'Release action/call mismatch: missing='+str(sorted(required-grants))+' unused='+str(sorted(grants-required)))
    require(all(s['Effect']=='Allow' and set(s)<={'Sid','Effect','Action','Resource','Condition'} for s in role.values()),'Release statement shape')
    stars={a for s in role.values() if '*' in listify(s['Resource']) for a in listify(s['Action'])}
    require(stars=={'autoscaling:DescribeAutoScalingGroups','ec2:DescribeInstances','ec2:DescribeAddresses','ec2:DescribeNetworkInterfaceAttribute','ecs:DescribeTaskDefinition','ssm:GetCommandInvocation'},'Release resource-star action')
    revisions=prefix%'ecs'+'task-definition/ec-portfolio-demo-api:*'
    desired=prefix%'ssm'+'parameter/ec-portfolio/demo/deploy/desired-image-sha'
    exact={'RegisterApiRevision':(revisions,None),'SetApiRevision':(prefix%'ecs'+'service/ec-portfolio-demo/ec-portfolio-demo-api',{'ArnLike':{'ecs:task-definition':revisions}}),
           'PassTaskRoles':(['arn:aws:iam::000000000000:role/ec-portfolio-demo-ecs-task-execution','arn:aws:iam::000000000000:role/ec-portfolio-demo-api-task'],{'StringEquals':{'iam:PassedToService':'ecs-tasks.amazonaws.com'}}),
           'SendSpotSmoke':(prefix%'ssm'+'document/ec-portfolio-demo-spot-smoke',None),'RecordDesiredImage':(desired,None),'FindImages':(prefix%'ecr'+'repository/ec-portfolio-demo-api',None)}
    for sid,(resource,condition) in exact.items():
        require(role[sid]['Resource']==resource and role[sid].get('Condition')==condition,'Release scope '+sid)
    keys=lambda sid:sorted(k for operator in role[sid]['Condition'] if operator!='Null' for k in role[sid]['Condition'][operator]['dynamodb:LeadingKeys'])
    require(all(role[sid]['Condition'].get('Null')=={'dynamodb:LeadingKeys':'false'} and role[sid]['Resource']==prefix%'dynamodb'+'table/ec-portfolio-demo-runtime-control' for sid in ('ReadReleaseState','CheckReleaseFence','WriteReleaseRecords')),'Release control scope')
    require(keys('WriteReleaseRecords')==['instance#*','lock#runtime','ready#*','run#api-release#*'] and keys('CheckReleaseFence')==['maintenance','mode'] and keys('ReadReleaseState')==['instance#*','maintenance','mode'],'Release control keys')
    trust=json.loads(resources['aws_iam_role.runtime_api_release']['assume_role_policy'])['Statement']
    machine=prefix%'states'+'stateMachine:ec-portfolio-demo-api-release'
    require(trust==[{'Effect':'Allow','Principal':{'Service':'states.amazonaws.com'},'Action':'sts:AssumeRole','Condition':{'StringEquals':{'aws:SourceAccount':'000000000000'},'ArnEquals':{'aws:SourceArn':machine}}}],'Release role trust')
    publish_trust=json.loads(resources['aws_iam_role.github_api_publish']['assume_role_policy'])['Statement']
    require(publish_trust==[{'Sid':'GitHubMainPublication','Effect':'Allow','Principal':{'Federated':'arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com'},'Action':'sts:AssumeRoleWithWebIdentity',
             'Condition':{'StringEquals':{'token.actions.githubusercontent.com:aud':'sts.amazonaws.com','token.actions.githubusercontent.com:sub':'repo:nagi4757/ec-portfolio:ref:refs/heads/main'}}}],'Publish role trust')
    repository=prefix%'ecr'+'repository/ec-portfolio-demo-api'
    publish=statements('aws_iam_role_policy.github_api_publish')
    require({sid:s['Resource'] for sid,s in publish.items()}=={'GetEcrAuthorizationToken':'*','PublishImmutableApiImage':repository,'ReadLiveImage':desired},'Publish scope')
    require(publish['GetEcrAuthorizationToken']['Action']==['ecr:GetAuthorizationToken'] and publish['ReadLiveImage']['Action']==['ssm:GetParameter']
            and set(publish['PublishImmutableApiImage']['Action'])=={'ecr:BatchCheckLayerAvailability','ecr:BatchGetImage','ecr:CompleteLayerUpload','ecr:DescribeImages','ecr:InitiateLayerUpload','ecr:PutImage','ecr:UploadLayerPart'},'Publish actions')
    release=statements('aws_iam_role_policy.github_backend_release')
    require({sid:(s['Action'],s['Resource']) for sid,s in release.items()}=={'StartApiRelease':(['states:StartExecution'],machine),'ReadApiRelease':(['states:DescribeExecution'],prefix%'states'+'execution:ec-portfolio-demo-api-release:*')},'Release job scope')
    require(resources['aws_iam_role_policy.github_backend_release']['role']=='ec-portfolio-demo-github-backend-deploy','Release job role')
    return {'calls':sorted(required),'exact_action_set':True}

SCHEDULED_TIME='<aws.scheduler.scheduled-time>'
SCHEDULE_INPUTS={key:'{"scheduledTime":"'+SCHEDULED_TIME+'","trigger":"scheduler"}' for key in ('day_open','ready_check','origin_guard_tick')}
SCHEDULE_INPUTS['day_close']='{"parkEip":"od","rdsStop":"schedule","scheduledTime":"'+SCHEDULED_TIME+'","trigger":"scheduler"}'

def verify_schedule_inputs(resources):
    """The raw target input of each schedule, exactly as Terraform renders it. Scheduler substitutes only the
    literal placeholder: an input that decodes to the same JSON with < or > escaped fails every run as BadInput."""
    prefix='aws_scheduler_schedule.runtime_orchestration['
    inputs={json.loads(k[len(prefix):-1]):v['target'][0]['input'] for k,v in resources.items() if k.startswith(prefix)}
    require(set(inputs)==set(SCHEDULE_INPUTS),'Scheduled workflow inputs')
    for key,raw in SCHEDULE_INPUTS.items():
        require(inputs[key]==raw,'Schedule input is not the exact raw input with the literal placeholder: '+key)
    return sorted(inputs)

if __name__=='__main__':
    spec=importlib.util.spec_from_file_location('source_export',DEMO/'scripts/cold-standby-plan-export.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    resources=module.export(module.fixture_context())['resources']
    report=verify(resources)
    grants=module.export_grants(module.fixture_context())['resources'];context=module.complete_context(module.fixture_context())
    report['p3c0_grants']=verify_grants(resources,grants,context)
    # Each widening of either grant must be refused by the contract above.
    def widened(address,edit):
        copy=json.loads(json.dumps(grants));document=json.loads(copy[address]['policy']);edit(document['Statement']);copy[address]['policy']=json.dumps(document);return copy
    role,topic='aws_iam_role_policy.scheduler_runtime_control','aws_sns_topic_policy.alerts'
    standby='arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-od-standby'
    negatives=[widened(role,lambda s:s[2]['Resource'].append(standby)),widened(role,lambda s:s[2].update(Resource=s[2]['Resource'][:3])),
               widened(role,lambda s:s[2].update(Action=['states:StartExecution','states:StopExecution'])),widened(role,lambda s:s[2].update(Resource=['*'])),
               widened(role,lambda s:s[0]['Action'].append('ec2:TerminateInstances')),widened(role,lambda s:s.insert(2,dict(s[2],Sid='Extra'))),
               widened(topic,lambda s:s[2]['Condition']['ArnEquals']['aws:SourceArn'].append('arn:aws:events:ap-northeast-1:000000000000:rule/ec-portfolio-demo-origin-guard-signals')),
               widened(topic,lambda s:s[2].update(Principal='*')),widened(topic,lambda s:s[2]['Condition'].update(StringEquals={'aws:SourceAccount':'111111111111'})),
               widened(topic,lambda s:s[0].update(Principal={'Service':'events.amazonaws.com'}))]
    refused=0
    for case in negatives:
        try:verify_grants(resources,case,context)
        except (ValueError,KeyError,TypeError):refused+=1
    require(refused==len(negatives),'A widened grant passed the contract')
    report['p3c0_grants']['widening_refused']=str(refused)+'/'+str(len(negatives))
    release=module.export_release(module.fixture_context())['resources']
    report['api_release']=verify_release(release)
    def changed_release(address,edit,field='policy'):
        copy=json.loads(json.dumps(release));document=json.loads(copy[address][field]);edit(document['Statement'] if field!='definition' else document['States']);copy[address][field]=json.dumps(document);return copy
    by_sid=lambda statements,sid:next(s for s in statements if s['Sid']==sid)
    run,publish,start='aws_iam_role_policy.runtime_api_release','aws_iam_role_policy.github_api_publish','aws_iam_role_policy.github_backend_release'
    negatives=[changed_release(run,lambda s:by_sid(s,'RegisterApiRevision').update(Resource='*')),changed_release(run,lambda s:by_sid(s,'SetApiRevision').pop('Condition')),
               changed_release(run,lambda s:by_sid(s,'PassTaskRoles').update(Resource='arn:aws:iam::000000000000:role/*')),changed_release(run,lambda s:by_sid(s,'PassTaskRoles').pop('Condition')),
               changed_release(run,lambda s:by_sid(s,'SendSpotSmoke').update(Resource='arn:aws:ssm:ap-northeast-1::document/AWS-RunShellScript')),
               changed_release(run,lambda s:by_sid(s,'WriteReleaseRecords')['Condition']['ForAllValues:StringLike']['dynamodb:LeadingKeys'].append('mode')),
               changed_release(run,lambda s:by_sid(s,'WriteReleaseRecords').pop('Condition')),changed_release(run,lambda s:by_sid(s,'RecordDesiredImage').update(Resource='*')),
               changed_release(run,lambda s:s.append({'Sid':'Extra','Effect':'Allow','Action':['ec2:StopInstances'],'Resource':'*'})),changed_release(run,lambda s:by_sid(s,'RecordDesiredImage')['Action'].remove('ssm:PutParameter')),
               changed_release('aws_iam_role.runtime_api_release',lambda s:s[0].pop('Condition'),'assume_role_policy'),
               changed_release('aws_iam_role.github_api_publish',lambda s:s[0]['Condition']['StringEquals'].update({'token.actions.githubusercontent.com:sub':'repo:nagi4757/ec-portfolio:*'}),'assume_role_policy'),
               changed_release(publish,lambda s:by_sid(s,'PublishImmutableApiImage').update(Resource='*')),changed_release(publish,lambda s:by_sid(s,'ReadLiveImage')['Action'].append('ssm:PutParameter')),
               changed_release(publish,lambda s:s.append(dict(by_sid(s,'ReadLiveImage'),Sid='Extra'))),changed_release(start,lambda s:by_sid(s,'StartApiRelease').update(Resource='*')),
               changed_release(start,lambda s:by_sid(s,'StartApiRelease')['Action'].append('states:StopExecution')),
               changed_release('aws_sfn_state_machine.api_release',lambda s:s['Deploy'].update(Resource='arn:aws:states:::aws-sdk:ecs:deleteService'),'definition')]
    refused=0
    for case in negatives:
        try:verify_release(case)
        except (ValueError,KeyError,TypeError):refused+=1
    require(refused==len(negatives),'A widened release grant passed the contract')
    report['api_release']['widening_refused']=str(refused)+'/'+str(len(negatives))
    report['schedule_inputs']={'raw_literal_placeholder':verify_schedule_inputs(resources)}
    # Each changed input must be refused, the escaped one too although it decodes to the same JSON.
    def changed(key,edit):
        copy=json.loads(json.dumps(resources));target=copy['aws_scheduler_schedule.runtime_orchestration["'+key+'"]']['target'][0];target['input']=edit(target['input']);return copy
    escaped=lambda s:s.replace('<','\\u003c').replace('>','\\u003e')
    require(json.loads(escaped(SCHEDULE_INPUTS['day_open']))==json.loads(SCHEDULE_INPUTS['day_open']),'The escaped input no longer decodes to the same JSON')
    inputs=[changed('day_open',escaped),changed('day_close',escaped),changed('ready_check',lambda s:s.replace('<','\\u003c')),
            changed('origin_guard_tick',lambda s:s.replace(SCHEDULED_TIME,'2026-12-07T23:00:00Z')),
            changed('day_close',lambda s:s.replace('"parkEip":"od",','')),changed('day_close',lambda s:s.replace('"rdsStop":"schedule"','"rdsStop":"none"')),
            changed('day_open',lambda s:'{"rdsStop":"schedule",'+s[1:]),changed('ready_check',lambda s:s.replace('"scheduler"','"manual"')),
            changed('origin_guard_tick',lambda s:json.dumps(json.loads(s))),
            {k:v for k,v in resources.items() if k!='aws_scheduler_schedule.runtime_orchestration["ready_check"]'}]
    refused=0
    for case in inputs:
        try:verify_schedule_inputs(case)
        except (ValueError,KeyError,TypeError):refused+=1
    require(refused==len(inputs),'A changed schedule input passed the contract')
    report['schedule_inputs']['changed_input_refused']=str(refused)+'/'+str(len(inputs))
    print(json.dumps(report,indent=2))
