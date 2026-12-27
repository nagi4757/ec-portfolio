#!/usr/bin/env node
// Fully offline JSONata and ASL replay. Fake account/IDs only. No network or AWS SDK.
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
const here=path.dirname(fileURLToPath(import.meta.url));
const jsonata=createRequire(import.meta.url)(path.resolve(here,'vendor/jsonata.min.js'));
const fixed=Date.parse('2026-10-21T09:00:00.000Z');
// A cancelled transaction's Cause as Step Functions reports it (2026-12-10): one reason per item, in order. The Request ID is synthetic.
export const cancelCause=(reasons,attempt=1)=>`Transaction cancelled, please refer cancellation reasons for specific reasons [${reasons.join(', ')}] (Service: DynamoDb, Status Code: 400, Request ID: MOCKREQUEST${'0'.repeat(41)}) (SDK Attempt Count: ${attempt})`;
export const vars={table_name:'ec-portfolio-demo-runtime-control',timeout_seconds:9000,rehearsal_arming_max_ms:14400000,lease_ms:9600000,write_window_ms:8880000,write_margin_ms:120000,asg_name:'ec-portfolio-demo-ecs-spot',db_instance_identifier:'ec-portfolio-demo',od_instance_id:'i-00000000000000001',od_eni_id:'eni-00000000000000001',eip_allocation_id:'eipalloc-00000000000000001',spot_instance_profile_arn:'arn:aws:iam::111111111111:instance-profile/ec-portfolio-demo-ecs-spot',od_instance_profile_arn:'arn:aws:iam::111111111111:instance-profile/ec-portfolio-demo-ec2',ecs_cluster_arn:'arn:aws:ecs:ap-northeast-1:111111111111:cluster/ec-portfolio-demo',ecs_service_name:'ec-portfolio-demo-api',desired_image_parameter:'/ec-portfolio/demo/deploy/desired-image-sha',od_readiness_document_name:'ec-portfolio-demo-od-readiness',spot_smoke_document_name:'ec-portfolio-demo-spot-smoke',origin_guard_arn:'arn:aws:states:ap-northeast-1:111111111111:stateMachine:ec-portfolio-demo-origin-guard',od_standby_arn:'arn:aws:states:ap-northeast-1:111111111111:stateMachine:ec-portfolio-demo-od-standby',cloudfront_domain:'d0000000000000.cloudfront.net',expected_image_repository:'111111111111.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api',expected_image_sha:'a'.repeat(40),scheduler_group_name:'ec-portfolio-demo-runtime',name_prefix:'ec-portfolio-demo',template_family:'ec-portfolio-demo-api-template',template_image_tag:'set-by-api-release',service_family:'ec-portfolio-demo-api',image_repository_name:'ec-portfolio-demo-api'};
export const readDoc=(name,over={})=>JSON.parse(fs.readFileSync(path.join(here,'../state-machines',name+'.asl.json'),'utf8').replace(/\$\{([a-z_]+)\}/g,(_,key)=>{const table={...vars,...over};assert.ok(key in table,'Unknown template var '+key);return table[key]}));
const names=['day-open','ready-check','day-close','origin-guard','od-standby'];
const OD=vars.od_instance_id,SPOT='i-00000000000000002',TD='arn:aws:ecs:ap-northeast-1:111111111111:task-definition/ec-portfolio-demo-api:42';
const clone=x=>structuredClone(x);
export const pinnedDocuments={[vars.od_readiness_document_name]:'3',[vars.spot_smoke_document_name]:'3'};
export async function evaluate(expr,b={},now=fixed){const e=jsonata(expr.startsWith('{% ')?expr.slice(3,-3):expr);e.registerFunction('millis',()=>now);e.registerFunction('uuid',()=>crypto.randomUUID());return await e.evaluate({},b)}
export async function transform(x,b,now){if(typeof x==='string'&&x.startsWith('{% '))return evaluate(x,b,now);if(Array.isArray(x))return Promise.all(x.map(y=>transform(y,b,now)));if(x&&typeof x==='object')return Object.fromEntries(await Promise.all(Object.entries(x).map(async([k,v])=>[k,await transform(v,b,now)])));return x}
const scalar=x=>x?.S??(x?.N!==undefined?Number(x.N):x?.BOOL!==undefined?x.BOOL:x?.Bool!==undefined?x.Bool:x);
// A deliberately strict parser for the DynamoDB condition subset used by the actual ASL. Values of different types are never
// equal or ordered, as in DynamoDB (JavaScript would order '1' and 2).
export function condition(expr,item,values={},names={}){
 const toks=expr.match(/attribute_not_exists|attribute_exists|\bAND\b|\bOR\b|\bIN\b|[#:][A-Za-z0-9_]+|[A-Za-z][A-Za-z0-9_]*|<>|<=|>=|=|<|>|\(|\)|,/g)||[];let i=0;
 const value=()=>{const t=toks[i++];return t?.startsWith(':')?scalar(values[t]):scalar(item[names[t]??t])};
 const atom=()=>{let t=toks[i];if(t==='('){i++;const v=or();assert.equal(toks[i++],')');return v}if(t==='attribute_exists'||t==='attribute_not_exists'){i++;assert.equal(toks[i++],'(');const name=names[toks[i]]??toks[i];i++;assert.equal(toks[i++],')');return t==='attribute_exists'?item[name]!==undefined:item[name]===undefined}const a=value(),op=toks[i++];if(op==='IN'){assert.equal(toks[i++],'(');const vals=[value()];while(toks[i]===','){i++;vals.push(value())}assert.equal(toks[i++],')');return a!==undefined&&vals.includes(a)}const b=value();if(a===undefined||b===undefined)return false;if(typeof a!==typeof b)return op==='<>';return op==='='?a===b:op==='<>'?a!==b:op==='>'?a>b:op==='<'?a<b:op==='>='?a>=b:op==='<='?a<=b:(()=>{throw Error('unknown operator '+op)})()};
 const and=()=>{let v=atom();while(toks[i]==='AND'){i++;const r=atom();v=v&&r}return v};const or=()=>{let v=and();while(toks[i]==='OR'){i++;const r=and();v=v||r}return v};const result=or();assert.equal(i,toks.length,'Condition parser consumed whole expression');return result;
}
export const eniOf=id=>id===OD?vars.od_eni_id:'eni-'+id.slice(2);
const op0=resource=>resource.split(':').at(-1);
export function fixture(options={}){
 const o={now:fixed,mode:{pk:{S:'mode'},enabled:{BOOL:true},scope:{S:'rehearsal'},approvalRef:{S:'MOCK-offline'},armedUntil:{S:new Date(fixed+3600000).toISOString()},state:{S:'off'}},holder:OD,odState:'stopped',odPublic:false,dbStatus:'available',desired:0,spots:[],...options};
 const store=new Map([['mode',clone(o.mode)]]);if(o.maintenance)store.set('maintenance',{pk:{S:'maintenance'}});if(o.hold)store.set('standby-hold',{pk:{S:'standby-hold'}});if(o.day)store.set('day#2026-10-21',clone(o.day));if(o.ready)for(const[id,item]of Object.entries(o.ready))store.set('ready#'+id,clone(item));if(o.lock)store.set('lock#runtime',clone(o.lock));if(o.promotion)store.set('promotion',clone(o.promotion));if(o.instanceRecord)store.set('instance#'+SPOT,clone(o.instanceRecord));
 const m={o,store,writes:[],calls:[],trace:[],now:o.now,changed:false};
 const instance=(id)=>({InstanceId:id,NetworkInterfaces:[{NetworkInterfaceId:eniOf(id)}],State:{Name:id===OD?o.odState:(o.spotState??'running')},InstanceLifecycle:id===OD?undefined:'spot',IamInstanceProfile:{Arn:id===OD?vars.od_instance_profile_arn:(o.badSpotProfile?'arn:aws:iam::111111111111:instance-profile/foreign':vars.spot_instance_profile_arn)},LaunchTime:new Date(id===OD&&o.odLaunchAt?o.odLaunchAt:id!==OD&&o.spotLaunchAt?o.spotLaunchAt:fixed-1800000).toISOString(),...(id===OD&&o.odPublic?{PublicIpAddress:'192.0.2.1'}:id===SPOT&&!o.spotNoPublic?{PublicIpAddress:o.spotPublicIp??'192.0.2.2'}:{})});
 function tx(items){
  const txKeys=items.map(x=>Object.values(x)[0].Key?.pk.S??Object.values(x)[0].Item?.pk.S);assert.equal(new Set(txKeys).size,txKeys.length);
  for(const item of items){const v=Object.values(item)[0],expr=(v.ConditionExpression??'')+' '+(v.UpdateExpression??'');for(const key of Object.keys(v.ExpressionAttributeValues??{}))assert.ok(new RegExp(key+'(?![A-Za-z0-9_])').test(expr),'Unused expression value '+key);for(const key of Object.keys(v.ExpressionAttributeNames??{}))assert.ok(new RegExp(key+'(?![A-Za-z0-9_])').test(expr),'Unused expression name '+key);const check=x=>{if(Array.isArray(x))x.forEach(check);else if(x&&typeof x==='object'){assert.ok(!('BOOL' in x),'SDK AttributeValue requires Bool');Object.values(x).forEach(check)}};check(item);}
  // DynamoDB evaluates every item and names a reason for each in the Cause, so a refusal of several items shows them all.
  const reasons=items.map(item=>{const v=Object.values(item)[0],key=v.Key?.pk.S??v.Item?.pk.S;assert.ok(key,'DDB exact key');return v.ConditionExpression&&!condition(v.ConditionExpression,store.get(key)??{},v.ExpressionAttributeValues,v.ExpressionAttributeNames)?'ConditionalCheckFailed':'None'});
  if(reasons.includes('ConditionalCheckFailed'))throw Object.assign(Error('conditional failure '+reasons.join(',')),{awsError:'DynamoDb.TransactionCanceledException',cause:cancelCause(reasons)});
  for(const item of items){const[k,v]=Object.entries(item)[0],key=v.Key?.pk.S??v.Item?.pk.S;if(k==='ConditionCheck')continue;if(k==='Put')store.set(key,clone(v.Item));else if(k==='Delete')store.delete(key);else if(k==='Update'){
    const obj=clone(store.get(key)??{pk:{S:key}}),names=v.ExpressionAttributeNames??{},values=v.ExpressionAttributeValues??{},expr=v.UpdateExpression;
    const set=expr.match(/SET (.*?)(?: ADD |$)/)?.[1];if(set)for(const part of set.split(/,(?![^()]*\))/)){const[field,val]=part.trim().split(/\s*=\s*/);if(val.startsWith('if_not_exists')){const fallback=val.match(/,\s*(:\w+)\)/)[1];if(obj[names[field]??field]===undefined)obj[names[field]??field]=clone(values[fallback]);}else obj[names[field]??field]=clone(values[val])}
    const add=expr.match(/(?:^| )ADD (.*)$/)?.[1];if(add)for(const part of add.split(',')){const[field,val]=part.trim().split(/\s+/);obj[names[field]??field]={N:String(Number(obj[field]?.N??0)+Number(values[val].N))}}
    store.set(key,obj)
  }m.writes.push({operation:'ddb:'+k,key});}return {};
 }
 m.call=async(resource,args,state)=>{
  m.calls.push({resource,args,state,attempt:m.attempt??0});
  if(o.midHook)await o.midHook(state,m);if(o.disarmAt===state)store.get('mode').enabled.BOOL=false;
  if(o.failAt===state)throw Object.assign(Error('mock injected failure'),{awsError:o.error??'States.TaskFailed',...('cause' in o?{cause:o.cause}:{})});
  // One scripted failure per call of the state, in order; applied: the write took effect before its error (a lost response).
  const scripted=o.failures?.[state]?.shift();if(scripted){if(scripted.applied&&op0(resource)==='associateAddress')o.holder=args.InstanceId;throw Object.assign(Error('mock scripted failure'),{awsError:scripted.error,...('cause' in scripted?{cause:scripted.cause}:{})})}
  if(o.conflicts?.[state]>0){o.conflicts[state]--;throw Object.assign(Error('mock cancelled [TransactionConflict]'),{awsError:'DynamoDb.TransactionCanceledException'})}
  const op=resource.split(':').at(-1);
  if(op==='getItem')return store.has(args.Key.pk.S)?{Item:clone(store.get(args.Key.pk.S))}:{};
  if(op==='transactWriteItems')return tx(args.TransactItems);
  if(op==='getSchedule'){
   const tag=args.Name.split('-').slice(-2).join('-'),table={'rds-start':['DISABLED','cron(50 9 ? * MON-FRI *)','ENABLED','cron(50 9 ? * MON-FRI *)'],'ec2-start':['DISABLED','cron(0 10 ? * MON-FRI *)','ENABLED','cron(0 10 ? * MON-FRI *)'],'ec2-stop':['ENABLED','cron(15 0-6,22-23 * * ? *)','ENABLED','cron(0 17 ? * MON-FRI *)'],'rds-stop':['ENABLED','cron(30 22 ? * MON-FRI *)','ENABLED','cron(10 17 ? * MON-FRI *)']};const row=table[tag],prod=o.mode?.scope?.S==='production';return {State:o.badLegacy?'ENABLED':row[prod?0:2],ScheduleExpression:o.badLegacy?'rate(1 minute)':row[prod?1:3],ScheduleExpressionTimezone:'Asia/Tokyo',FlexibleTimeWindow:{Mode:'OFF'}}
  }
  if(op==='describeAutoScalingGroups')return {AutoScalingGroups:[{AutoScalingGroupName:vars.asg_name,MinSize:0,MaxSize:2,CapacityRebalance:o.capacityRebalance??false,DesiredCapacity:o.desired,Instances:o.spots.map(id=>({InstanceId:id,LifecycleState:o.spotNeverReady?'Pending':(o.spotLifecycle??'InService'),HealthStatus:'Healthy'}))}]};
  if(op==='describeInstances')return {Reservations:[{Instances:(args.InstanceIds??o.spots).map(instance)}]};
  if(op==='describeAddresses')return {Addresses:[{AllocationId:vars.eip_allocation_id,PublicIp:'198.51.100.1',...(o.holder?{InstanceId:o.holder,NetworkInterfaceId:eniOf(o.holder)}:o.staleEni?{NetworkInterfaceId:o.staleEni}:{})}]};
  if(op==='describeNetworkInterfaceAttribute')return {AssociatePublicIpAddress:o.odPublic};
  if(op==='describeDBInstances')return {DbInstances:[{DbInstanceIdentifier:vars.db_instance_identifier,DbInstanceStatus:o.dbStatus}]};
  if(op==='describeServices')return {Services:[{ServiceName:vars.ecs_service_name,TaskDefinition:TD,DesiredCount:o.service?.desired??1,RunningCount:o.service?.running??1,PendingCount:o.service?.pending??0}]};
  if(op==='describeTaskDefinition')return {TaskDefinition:{ContainerDefinitions:[{Name:'api',Image:vars.expected_image_repository+':'+(o.badSha?'latest':vars.expected_image_sha)}]}};
  if(op==='describeInstanceInformation')return {InstanceInformationList:[{InstanceId:OD,PingStatus:'Online',AgentVersion:'3.3.4000.0'}]};
  if(op==='getCommandInvocation'){const script=o.invocations?.[state];if(script?.length)return clone(script.length>1?script.shift():script[0]);const fail=o.commandFail||(o.commandFailAt??[]).some(x=>state.startsWith(x));return {Status:fail?'Failed':'Success',ResponseCode:fail?1:0}};
  m.writes.push({operation:op,args,state});
  if(op==='setDesiredCapacity'){o.desired=args.DesiredCapacity;o.spots=o.desired?[SPOT]:[];}
  if(op==='startDBInstance')o.dbStatus=o.rdsNeverReady?'starting':'available';
  if(op==='stopDBInstance')o.dbStatus='stopping';
  if(op==='modifyNetworkInterfaceAttribute'){assert.equal(typeof args.AssociatePublicIpAddress,'boolean');o.odPublic=args.AssociatePublicIpAddress;}
  if(op==='startInstances')o.odState='running';
  if(op==='stopInstances')o.odState='stopped';
  if(op==='associateAddress'&&!o.eipNoChange){o.holder=args.InstanceId;delete o.staleEni}
  if(op==='sendCommand'){assert.equal(args.DocumentVersion,pinnedDocuments[args.DocumentName]);if(Number(args.DocumentVersion)>(o.documentsAt??3))throw Object.assign(Error('mock document version absent'),{awsError:'Ssm.InvalidDocumentVersion'});assert.match(args.Parameters.expectedImageRepository[0],/^111111111111\.dkr\.ecr\.ap-northeast-1\.amazonaws\.com\/ec-portfolio-demo-api$/);assert.equal(args.Parameters.expectedTaskDefinitionArn[0],TD);assert.match(args.Parameters.expectedImageSha[0],/^[a-f0-9]{40}$/);assert.ok(['local','endToEnd'].includes(args.Parameters.checkMode[0]));}if(op==='sendCommand')return {Command:{CommandId:'00000000-0000-0000-0000-000000000001'}};
  if(op==='startExecution'){
   const input=JSON.parse(args.Input);assert.equal(input.trigger,'manual');
   // Child outcomes are explicit fixtures, not a claimed live SFN integration.
   if(args.StateMachineArn===vars.od_standby_arn&&o.childPrepareOd&&input.action==='prepare'){o.odState='running';o.odPublic=true;o.holder=OD;store.get('mode').state.S='od-active';store.set('ready#'+OD,{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},validUntil:{N:String(m.now+600000)}});}if(args.StateMachineArn===vars.origin_guard_arn&&!o.childNoChange){o.holder=['promote-od','promote-od-early','restore-od','park-od'].includes(input.intent)?OD:input.target;const mode=store.get('mode');if(input.intent!=='park-od'&&input.intent!=='promote-od-early')mode.state.S=o.holder===OD?'od-active':'spot-active'}
   return {ExecutionArn:'arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:child',StartDate:new Date(m.now).toISOString()};
  }
  return {};
 };
 return m;
}
export async function replay(doc,m,input={trigger:'manual',scheduledTime:'manual-MOCK'},limit=1000,execution='test'){
 let stateName=doc.StartAt,variables={},stateInput=clone(input);const started=new Date(m.now).toISOString();
 for(let step=0;step<limit;step++){
  const state=doc.States[stateName];assert.ok(state,'State exists '+stateName);m.trace.push(stateName);
  if(state.Type==='Fail')return {status:'FAIL',error:state.Error,m};const context={Execution:{Id:'arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:'+execution,StartTime:started,...(m.o.redrive?{RedriveCount:m.o.redrive}:{})},State:{EnteredTime:new Date(m.now).toISOString()}};
  let result,b={...variables,states:{input:stateInput,context}};
  try{
   if(state.Type==='Task'){const tries={};for(;;){const args=await transform(state.Arguments,b,m.now);m.attempt=Object.values(tries).reduce((a,n)=>a+n,0);try{result=await m.call(state.Resource,args,stateName);break}catch(error){const i=retrier(state,error);if(i<0||(tries[i]??0)>=state.Retry[i].MaxAttempts)throw error;const r=state.Retry[i];m.now+=r.IntervalSeconds*1000*(r.BackoffRate??2)**(tries[i]??0);tries[i]=(tries[i]??0)+1;m.retries=(m.retries??0)+1}}b={...variables,states:{input:stateInput,context,result}}}
   if(state.Type==='Succeed')return {status:'PASS',m,output:state.Output?await transform(state.Output,b,m.now):stateInput};
   if(state.Type==='Choice'){let next=state.Default;for(const choice of state.Choices){if(await evaluate(choice.Condition,b,m.now)){next=choice.Next;break}}stateName=next;continue}
   if(state.Type==='Wait')m.now=state.Timestamp?Date.parse(await transform(state.Timestamp,b,m.now)):m.now+state.Seconds*1000;
   if(state.Assign){const values=await transform(state.Assign,b,m.now);for(const[k,v]of Object.entries(values)){if(v===undefined)throw Error('Undefined Assign '+k);variables[k]=v}}
   stateInput=state.Output?await transform(state.Output,b,m.now):state.Type==='Task'?result:stateInput;
   if(state.End)return {status:'PASS',m};stateName=state.Next;
  }catch(error){const caught=state.Catch?.find(x=>x.ErrorEquals.includes(error.awsError??'States.QueryEvaluationError')||x.ErrorEquals.includes('States.ALL'));if(caught){const errorOutput={Error:error.awsError??'States.QueryEvaluationError',Cause:'cause' in error?error.cause:error.message};let assigned={};if(caught.Assign){assigned=await transform(caught.Assign,{...variables,states:{input:stateInput,context,errorOutput}},m.now);for(const[k,v]of Object.entries(assigned)){if(v===undefined)throw Error('Undefined Assign '+k);variables[k]=v}}(m.caught??=[]).push({state:stateName,next:caught.Next,errorOutput,assigned});stateName=caught.Next;continue}return {status:'ERROR',error:error.message,stateName,m}}
 }
 return {status:'LIMIT',m};
}
// The first retrier whose ErrorEquals names the error, States.ALL, or States.TaskFailed (every Task error but States.Timeout).
export function retrier(state,error){if(!error.awsError)return -1;return (state.Retry??[]).findIndex(r=>r.ErrorEquals.includes(error.awsError)||r.ErrorEquals.includes('States.ALL')||(r.ErrorEquals.includes('States.TaskFailed')&&error.awsError!=='States.Timeout'))}
function walk(obj,fn){if(typeof obj==='string'){if(obj.startsWith('{% '))fn(obj)}else if(Array.isArray(obj))obj.forEach(v=>walk(v,fn));else if(obj&&typeof obj==='object')Object.values(obj).forEach(v=>walk(v,fn))}
// DynamoDB rejects a reserved word used as a bare attribute name at run time (ValidationException), which the strict
// fixture interpreter above does not model. #name aliases and :value placeholders are escaped by definition; clause keywords
// and operators are syntax, and a function name is syntax only when a parenthesis follows it.
const DDB_EXPRESSION_KEYS=['UpdateExpression','ConditionExpression','ProjectionExpression','KeyConditionExpression','FilterExpression'];
const DDB_KEYWORDS=new Set(['SET','REMOVE','ADD','DELETE','AND','OR','NOT','IN','BETWEEN']);
const DDB_FUNCTIONS=new Set(['ATTRIBUTE_EXISTS','ATTRIBUTE_NOT_EXISTS','ATTRIBUTE_TYPE','BEGINS_WITH','CONTAINS','SIZE','IF_NOT_EXISTS','LIST_APPEND']);
export const ddbReservedWords=()=>new Set(fs.readFileSync(path.join(here,'fixtures/dynamodb-reserved-words.txt'),'utf8').split('\n').map(x=>x.trim()).filter(x=>x&&!x.startsWith('#')).map(x=>x.toUpperCase()));
export function bareNames(expr){
 const out=[];for(const m of expr.replace(/[#:][A-Za-z0-9_]+/g,' ').matchAll(/[A-Za-z_][A-Za-z0-9_]*(\s*\()?/g)){const word=m[0].replace(/\s*\($/,''),upper=word.toUpperCase();if(DDB_KEYWORDS.has(upper)||(m[1]&&DDB_FUNCTIONS.has(upper)))continue;out.push(word)}
 return out;
}
export function unescapedReserved(doc,reserved){
 const out=[];const visit=(x,at)=>{if(Array.isArray(x))x.forEach((v,i)=>visit(v,at+'['+i+']'));else if(x&&typeof x==='object')for(const[k,v]of Object.entries(x)){if(DDB_EXPRESSION_KEYS.includes(k)&&typeof v==='string'){assert.ok(!v.startsWith('{% '),'DynamoDB expression is a literal string '+at+'.'+k);for(const word of bareNames(v))if(reserved.has(word.toUpperCase()))out.push(at+'.'+k+': '+word)}else visit(v,at+'.'+k)}};
 visit(doc.States,'States');return out;
}
export function contract(doc,name){
 assert.equal(doc.StartAt,'ReadMode');assert.equal(doc.QueryLanguage,'JSONata');assert.ok(doc.TimeoutSeconds>0);const states=doc.States,reachable=new Set(),queue=[doc.StartAt],parents={};
 for(const[n,s]of Object.entries(states)){assert.ok(['Task','Pass','Choice','Wait','Succeed','Fail'].includes(s.Type),n);const edges=[s.Next,s.Default,...(s.Choices??[]).map(x=>x.Next),...(s.Catch??[]).map(x=>x.Next)].filter(Boolean);for(const next of edges){assert.ok(states[next],n+' -> '+next);(parents[next]??=[]).push(n)}if(s.Type==='Task')assert.ok(s.Catch?.length,n+' has failure path');walk(s,x=>jsonata(x.slice(3,-3)));}
 while(queue.length){const n=queue.shift();if(reachable.has(n))continue;reachable.add(n);const s=states[n];queue.push(...[s.Next,s.Default,...(s.Choices??[]).map(x=>x.Next),...(s.Catch??[]).map(x=>x.Next)].filter(Boolean))}
 assert.equal(reachable.size,Object.keys(states).length,'All states reachable '+name);
 const unchecked=[doc.StartAt],visited=new Set();while(unchecked.length){const n=unchecked.shift();if(n==='ArmGate'||visited.has(n))continue;visited.add(n);const st=states[n];if(st.Type==='Task')assert.ok(/:(get|describe|list)/i.test(st.Resource),'ArmGate dominates every write '+n);unchecked.push(...[st.Next,st.Default,...(st.Choices??[]).map(x=>x.Next),...(st.Catch??[]).map(x=>x.Next)].filter(Boolean));}

 for(const[n,s]of Object.entries(states)){
  if(s.Type!=='Task')continue;const op=s.Resource.split(':').at(-1);const read=/^(get|describe|list|batchGet)/i.test(op);
  if(!read&&op!=='transactWriteItems'){
   assert.deepEqual(parents[n],['Fence'+n],'Every external write directly preceded only by its fence '+n);assert.ok(states['Fence'+n].Resource.endsWith(':transactWriteItems'));assert.match(typeof s.Arguments==='string'?s.Arguments:Object.values(s.Arguments)[0],/\$assert\(/,'Direct-redrive argument guard '+n);
  }
  if(op==='associateAddress')assert.equal(name,'origin-guard','Single EIP writer');
  if(op==='transactWriteItems'){
   const tx=s.Arguments.TransactItems;const keys=tx.map(x=>Object.values(x)[0].Key?.pk?.S??Object.values(x)[0].Item?.pk?.S);assert.equal(new Set(keys).size,keys.length,'No duplicate items in transaction '+n);
   const mode=tx.map(x=>x.ConditionCheck??x.Update).find(x=>x?.Key?.pk?.S==='mode');assert.ok(mode,'Every transaction has arming mode condition '+n);assert.match(mode.ConditionExpression,/enabled = :yes/);assert.match(mode.ConditionExpression,/armedUntil > :nowUtc/);assert.match(mode.ConditionExpression,/approvalRef = :approval/);assert.ok(tx.some(x=>x.ConditionCheck?.Key.pk.S==='maintenance'));assert.match(mode.ConditionExpression,/:currentRedrive = :zero/);assert.match(mode.ConditionExpression,/:writeUntil > :nowMs/);assert.equal(mode.ExpressionAttributeValues[':yes'].Bool,true);assert.ok(!('BOOL' in mode.ExpressionAttributeValues[':yes']));
   if(n!=='Bootstrap'&&n!=='CloseMode'&&!tx.some(x=>x.Put?.Item.pk.S==='lock#runtime')){
    const lock=tx.map(x=>x.Update??x.Delete).find(x=>x?.Key?.pk?.S==='lock#runtime');assert.ok(lock,n);for(const term of ['#owner = :owner','lockToken = :token','expiresAt > :minExpiry','writeUntil > :now','redriveCount = :zero',':currentRedrive = :zero'])assert.ok(lock.ConditionExpression.includes(term),n+' '+term);
   }
   assert.ok(!tx.some(x=>x.Put?.Item.pk.S==='mode'),'Mode never Put');
   for(const item of tx)if(item.Update?.Key.pk.S==='mode')assert.ok(!/enabled|scope|approvalRef|armedUntil/.test(item.Update.UpdateExpression),'Arming attrs never written');
  }
  assert.ok(!/terminateInstances|disassociateAddress|updateAutoScalingGroup|redriveExecution|completeLifecycleAction/.test(op));
 }
 if(name==='ready-check')assert.ok(Object.values(states).filter(x=>x.Type==='Task').every(x=>/:(get|describe)/i.test(x.Resource)),'Ready strictly read only');
}
let tests=0;async function test(label,fn){try{await fn();tests++;console.log('PASS '+label)}catch(e){console.error('FAIL '+label,e);process.exitCode=1;throw e}}
const armMode=()=>fixture().store.get('mode');
const bindings=(mode,request={trigger:'manual',scheduledTime:'manual-MOCK'},maintenance=false)=>({mode,request,maintenance,states:{context:{Execution:{StartTime:new Date(fixed).toISOString()},State:{EnteredTime:new Date(fixed).toISOString()}}}});
export async function main(){
 let expressionCount=0;
 for(const name of names){const doc=readDoc(name);await test('graph/fences/'+name,()=>contract(doc,name));walk(doc,()=>expressionCount++);
  const rejects=[['absent',{}],['disabled',{...armMode(),enabled:{BOOL:false}}],['scope',{...armMode(),scope:{S:'unknown'}}],['approval',{...armMode(),approvalRef:{S:''}}],['whitespace',{...armMode(),approvalRef:{S:'   '}}],['expired',{...armMode(),armedUntil:{S:new Date(fixed-1).toISOString()}}],['over4h',{...armMode(),armedUntil:{S:new Date(fixed+14400001).toISOString()}}]];
  for(const[label,mode]of rejects)await test('ArmGate/'+name+'/'+label,async()=>{const m=fixture({mode});const r=await replay(doc,m);assert.equal(r.status,'FAIL');assert.equal(r.error,'NotArmed');assert.equal(m.writes.length,0)});
  await test('ArmGate/'+name+'/maintenance',async()=>{const m=fixture({maintenance:true});const r=await replay(doc,m);assert.equal(r.error,'NotArmed');assert.equal(m.writes.length,0)});
  await test('ArmGate/'+name+'/rehearsal scheduler',async()=>{const m=fixture();const r=await replay(doc,m,{trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()});assert.equal(r.error,'NotArmed');assert.equal(m.writes.length,0)});
  await test('ArmGate/'+name+'/valid manual',async()=>assert.equal(await evaluate(doc.States.ArmGate.Choices[0].Condition,bindings(armMode())),true));
  await test('interlock/'+name,async()=>{const m=fixture({badLegacy:true});const r=await replay(doc,m);assert.equal(r.error,'Legacy.Interlock');assert.equal(m.writes.length,0)});
 }
 const reserved=ddbReservedWords();
 await test('DynamoDB reserved-word check: bare names only, case-insensitive',()=>{
  assert.ok(reserved.size>500&&reserved.has('TTL')&&reserved.has('STATUS'),'official reserved word list loaded');
  assert.deepEqual(bareNames('SET odStartedAt=:started, #ttl=:ttl ADD starts :one'),['odStartedAt','starts']);
  assert.deepEqual(bareNames('attribute_not_exists(pk) OR size (#t) > :n AND #at IN (:a, :b)'),['pk']);
  const doc={States:{A:{Arguments:{TransactItems:[{Update:{UpdateExpression:'SET ttl=:ttl, Status = :status, #at = :at, size = :size',ConditionExpression:'attribute_exists(pk)',ExpressionAttributeNames:{'#at':'at'}}}]}}}};
  const at='States.A.Arguments.TransactItems[0].Update.UpdateExpression: ';
  assert.deepEqual(unescapedReserved(doc,reserved),[at+'ttl',at+'Status',at+'size']);
 });
 for(const name of names)await test('DynamoDB expressions never use a reserved word unescaped/'+name,()=>{const bad=unescapedReserved(readDoc(name),reserved);assert.deepEqual(bad,[],name+': '+bad.join('; '))});
 await test('day-open real expression happy path',async()=>{const m=fixture();const r=await replay(readDoc('day-open'),m);assert.equal(r.status,'PASS',JSON.stringify({r:r.error,trace:m.trace}));assert.equal(m.o.odState,'stopped');assert.equal(m.o.holder,SPOT);assert.ok(m.writes.some(x=>x.operation==='setDesiredCapacity'));assert.ok(m.writes.filter(x=>x.operation==='sendCommand').some(x=>x.args.Parameters.checkMode[0]==='endToEnd'))});
 await test('RDS never ready blocks Spot and OD',async()=>{const m=fixture({dbStatus:'stopped',rdsNeverReady:true});const r=await replay(readDoc('day-open'),m);assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>['setDesiredCapacity','startInstances'].includes(x.operation)))});
 await test('bad live SHA blocks all writes',async()=>{const m=fixture({badSha:true});const r=await replay(readDoc('day-open'),m);assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('mid-run disarm blocks the next capacity write',async()=>{const m=fixture({disarmAt:'FenceSetDesired'});const r=await replay(readDoc('day-open'),m);assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'))});
 await test('day-close drains before parking and never starts OD',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,odState:'running',odPublic:true,desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('day-close'),m,{trigger:'manual',scheduledTime:'manual-close',rdsStop:'self',parkEip:'od'});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'stopped');assert.equal(m.o.odPublic,false);assert.equal(m.o.holder,OD);assert.equal(m.o.desired,0);assert.equal(m.o.dbStatus,'stopping');const park=m.writes.findIndex(x=>x.operation==='startExecution');assert.ok(park>m.writes.findIndex(x=>x.operation==='stopInstances'));assert.ok(!m.writes.some(x=>x.operation==='startInstances'))});
 const attestation=id=>({pk:{S:'ready#'+id},instanceId:{S:id},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(fixed-1000)},validUntil:{N:String(fixed+600000)}});
 await test('origin-guard promotes only attested production Spot',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,desired:1,spots:[SPOT],ready:{[SPOT]:attestation(SPOT)}});const r=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-guard',intent:'promote-spot',target:SPOT});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.holder,SPOT);assert.equal(m.store.get('promotion').holder.S,SPOT)});
 await test('unattested promotion fails with no EIP write',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,desired:1,spots:[SPOT]});const r=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-guard',intent:'promote-spot',target:SPOT});assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='associateAddress'))});
 await test('arbitrary EIP target rejected before writes',async()=>{const m=fixture();const r=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-foreign',intent:'promote-spot',target:'i-99999999999999999'});assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('EIP IAM failure is not retried blindly',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,desired:1,spots:[SPOT],ready:{[SPOT]:attestation(SPOT)},failAt:'Associate',error:'Ec2.UnauthorizedOperation'});const r=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-deny',intent:'promote-spot',target:SPOT});assert.equal(r.status,'FAIL');assert.equal(m.calls.filter(x=>x.state==='Associate').length,1)});
 await test('EIP response without holder change fails bounded verification',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,desired:1,spots:[SPOT],ready:{[SPOT]:attestation(SPOT)},eipNoChange:true});const r=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-mismatch',intent:'promote-spot',target:SPOT});assert.equal(r.status,'FAIL');assert.equal(m.calls.filter(x=>x.state==='VerifyAddress').length,6)});
 await test('OD cold standby prepares exact host and ends with actual simulated holder readback',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,holder:'',desired:1,spots:[SPOT]});const r=await replay(readDoc('od-standby'),m,operatorPrepare('none'));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'running');assert.equal(m.o.holder,OD);assert.equal(m.store.get('day#2026-10-21').starts.N,'1');assert.ok(m.writes.some(x=>x.operation==='putParameter'))});
 await test('standby-hold blocks automatic start',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,hold:true});const r=await replay(readDoc('od-standby'),m,operatorPrepare(OD));assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('daily automatic OD start cap',async()=>{const mode=armMode();mode.state.S='spot-active';const m=fixture({mode,day:{pk:{S:'day#2026-10-21'},starts:{N:'3'}}});const r=await replay(readDoc('od-standby'),m,operatorPrepare(OD));assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('supervisor enforces bounded OD deadline',async()=>{const mode=armMode();mode.state.S='od-active';const m=fixture({mode,odState:'running',odPublic:true,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed-1)}}});const r=await replay(readDoc('od-standby'),m,{trigger:'manual',scheduledTime:'manual-deadline',action:'supervise'});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'stopped');assert.equal(m.o.odPublic,false)});
 await extendedTests(test,armMode,attestation);
 await bootRaceTests(test,armMode);
 await leaseRaceTests(test);
 await spotRecoveredTests(test);
 await recoveryTests(test);
 await ownershipTests(test);
 await dayCloseTests(test);
 await leaseHandoffTests(test);
 await rdsStartTests(test);
 await interruptionTests(test);
 await unannouncedEndTests(test);
 await failedCheckTests(test);
 await eipRetryAdoptTests(test);
 await launchCooldownTests(test);
 await launchNoticeTests(test);
 await stableSkipTests(test);
 await guardHealthPrepareTests(test);
 await operatorPrepareTests(test);
 await healthResetTests(test);
 await prepareGateRereadTests(test);
 await minorUpgradeTests(test);
 await operatorStopTests(test);await stuckFailoverTests(test);
 const release=await import('./api-release.test.mjs');await release.apiReleaseTests(test);walk(release.releaseDoc(),()=>expressionCount++);
 console.log('RESULT: ASL STATIC/FIXTURE/MOCK PASS tests='+tests+' parsedExpressions='+expressionCount+'; real AWS calls=0; child outcomes are fixture simulations, not AWS verification');
}

async function extendedTests(test,armMode,attestation){
 const input=(extra={})=>({trigger:'manual',scheduledTime:'manual-extra',...extra});
 const mode=(state)=>({...armMode(),state:{S:state}});
 await test('P3-a2 CapacityRebalance hardening required before runtime writes',async()=>{const m=fixture({capacityRebalance:true});const r=await replay(readDoc('day-open'),m);assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('production morning refresh waits without a lease then refreshes ready before08:00',async()=>{const now=Date.parse('2026-10-21T22:15:00.000Z');const md=mode('off');md.scope.S='production';delete md.armedUntil;let noLease=false;const m=fixture({now,mode:md,midHook:async(state,m)=>{if(state==='RefreshSnapshot'){assert.ok(!m.store.has('lock#runtime'));noLease=true}}});const r=await replay(readDoc('day-open'),m,{trigger:'scheduler',scheduledTime:new Date(now).toISOString()});assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(noLease);assert.equal(new Date(m.now).toISOString().slice(11,16),'22:55');const ready=m.store.get('ready#'+SPOT);assert.ok(Number(ready.validUntil.N)>Date.parse('2026-10-21T23:00:00.000Z'))});
 await test('interruption during morning wait blocks refreshed write',async()=>{const now=Date.parse('2026-10-21T22:15:00.000Z');const md=mode('off');md.scope.S='production';delete md.armedUntil;let changed=false;const m=fixture({now,mode:md,midHook:async(state,m)=>{if(state==='RefreshSnapshot'){m.store.get('mode').enabled.BOOL=false;changed=true}}});const r=await replay(readDoc('day-open'),m,{trigger:'scheduler',scheduledTime:new Date(now).toISOString()});assert.equal(r.status,'FAIL');assert.ok(changed);assert.ok(!m.calls.some(x=>x.state==='RefreshReadySmoke'))});
 await test('duplicate execution has no external write',async()=>{const m=fixture();m.store.set('run#day-open#manual-extra',{pk:{S:'run#day-open#manual-extra'}});const r=await replay(readDoc('day-open'),m,input());assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('live lock cannot be adopted or overwritten',async()=>{const lock={pk:{S:'lock#runtime'},owner:{S:'foreign'},lockToken:{S:'foreign'},expiresAt:{N:String(fixed+9999999)}};const m=fixture({lock});const r=await replay(readDoc('day-open'),m,input());assert.equal(r.status,'FAIL');assert.equal(m.store.get('lock#runtime').owner.S,'foreign');assert.equal(m.writes.length,0)});
 const signal=(type,id=SPOT)=>({trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-event-0001',source:'aws.ec2','detail-type':type,detail:{'instance-id':id}}});
 const production=()=>{const x=mode('spot-active');x.scope.S='production';delete x.armedUntil;return x};
 await test('rebalance never boots OD',async()=>{const md=production(),m=fixture({mode:md,desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('od-standby'),m,signal('EC2 Instance Rebalance Recommendation'));assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'EventIgnored');assert.equal(m.writes.length,0);assert.deepEqual(m.calls.filter(c=>!/:(get|describe)[A-Za-z]*$/.test(c.resource)).map(c=>c.state),[]);assert.equal(m.store.has('lock#runtime'),false)});
 await test('foreign interruption never boots OD',async()=>{const m=fixture({mode:production(),desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('od-standby'),m,signal('EC2 Spot Instance Interruption Warning','i-99999999999999999'));assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'EventIgnored');assert.equal(m.writes.length,0);assert.deepEqual(m.calls.filter(c=>!/:(get|describe)[A-Za-z]*$/.test(c.resource)).map(c=>c.state),[]);assert.equal(m.store.has('lock#runtime'),false)});
 // A-1: the events the signals rule delivers to od-standby that it does not act on (12-07 and 12-08 alerts) end at
 // EventIgnored with no lease and no write. A holder loss it could act on, an undeliverable event and any other failure still fail.
 const delivered=(source,type,detail)=>({trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-'+type.replace(/ /g,'-'),source,'detail-type':type,detail}});
 const terminate=(id)=>delivered('aws.autoscaling','EC2 Instance-terminate Lifecycle Action',{AutoScalingGroupName:vars.asg_name,EC2InstanceId:id});
 const noWrite=(m)=>{assert.equal(m.writes.length,0);assert.deepEqual(m.calls.filter(c=>!/:(get|describe)[A-Za-z]*$/.test(c.resource)).map(c=>c.state),[])};
 const ignored=(r,m)=>{assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'EventIgnored');assert.equal(m.trace.includes('BootstrapGate'),false);assert.equal(m.store.has('lock#runtime'),false);noWrite(m)};
 const closing=()=>{const x=production();x.state.S='day-close';return x};
 for(const[name,event]of[
  ['an OD state change',delivered('aws.ec2','EC2 Instance State-change Notification',{'instance-id':OD,state:'running'})],
  ['a production Spot launch',delivered('aws.autoscaling','EC2 Instance Launch Successful',{AutoScalingGroupName:vars.asg_name,EC2InstanceId:SPOT})],
  ['a production Spot launch failure',delivered('aws.autoscaling','EC2 Instance Launch Unsuccessful',{AutoScalingGroupName:vars.asg_name,StatusMessage:'MOCK'})],
  ['a production API task stop',delivered('aws.ecs','ECS Task State Change',{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'})],
  ['the terminate hook of a host that does not hold the address',terminate('i-00000000000000003')]])
  await test('A-1 od-standby ignores '+name,async()=>{const m=fixture({mode:production(),desired:1,spots:[SPOT],holder:SPOT});ignored(await replay(readDoc('od-standby'),m,event),m)});
 await test('A-1 od-standby ignores the holder terminate hook of the day-close scale-in',async()=>{const m=fixture({mode:closing(),desired:0,spots:[SPOT],holder:SPOT});ignored(await replay(readDoc('od-standby'),m,terminate(SPOT)),m)});
 await test('A-1 a holder interruption still reaches the prepare',async()=>{const m=fixture({mode:production(),desired:1,spots:[SPOT],holder:SPOT});await replay(readDoc('od-standby'),m,signal('EC2 Spot Instance Interruption Warning'));assert.ok(m.trace.includes('PreparePath'));assert.equal(m.trace.includes('EventIgnored'),false)});
 for(const[name,md,options,event]of[
  ['a holder interruption the prepare cannot serve',production(),{dbStatus:'stopped'},signal('EC2 Spot Instance Interruption Warning')],
  ['a holder terminate hook under a standby hold',production(),{hold:true},terminate(SPOT)],
  ['a holder terminate hook while failover is being prepared',(()=>{const x=production();x.state.S='failover-prep';return x})(),{},terminate(SPOT)],
  ['a task stop from another cluster',production(),{},delivered('aws.ecs','ECS Task State Change',{clusterArn:'arn:aws:ecs:ap-northeast-1:111111111111:cluster/foreign',group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'})],
  ['an event from an unknown source',production(),{},delivered('evil','EC2 Instance State-change Notification',{'instance-id':OD})]])
  await test('A-1 od-standby still fails on '+name,async()=>{const m=fixture({mode:md,desired:1,spots:[SPOT],holder:SPOT,...options});const r=await replay(readDoc('od-standby'),m,event);assert.equal(r.status,'FAIL');assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.at(-2),'PrepareGate');noWrite(m)});
 // A-2: day-close holds the lease through its scale-in, so a Spot notice for the hosts it terminates ends at Done at once
 // instead of failing after BootstrapBusy (12-07 22:00). Outside day-close the notice is still recorded.
 await test('A-2 origin-guard leaves day-close Spot notices to the close without waiting for its lease',async()=>{for(const event of[terminate(SPOT),signal('EC2 Spot Instance Interruption Warning'),signal('EC2 Instance Rebalance Recommendation')]){const m=fixture({mode:closing(),desired:0,spots:[SPOT],holder:SPOT});foreignLease(m,3600000);const r=await replay(readDoc('origin-guard'),m,event);assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'Done');assert.equal(m.trace.includes('BootstrapGate'),false);assert.equal(m.store.get('lock#runtime').owner.S.endsWith(':guard'),true);noWrite(m)}});
 await test('A-2 origin-guard still records a Spot notice outside day-close',async()=>{for(const state of['spot-active','off']){const md=production();md.state.S=state;const m=fixture({mode:md,desired:1,spots:[SPOT],holder:state==='off'?'':SPOT});await replay(readDoc('origin-guard'),m,terminate(SPOT));assert.ok(m.trace.includes('RecordSignal'),state);assert.ok(m.store.get('instance#'+SPOT)?.terminatingAt,state)}});
 await test('holder interruption boots only exact OD',async()=>{const m=fixture({mode:production(),desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('od-standby'),m,signal('EC2 Spot Instance Interruption Warning'));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'running');assert.ok(m.writes.filter(x=>x.operation==='startInstances').every(x=>JSON.stringify(x.args.InstanceIds)===JSON.stringify([OD])))});
 await test('guard persists rebalance without requesting OD prepare',async()=>{const m=fixture({mode:production(),desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('origin-guard'),m,signal('EC2 Instance Rebalance Recommendation'));assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(m.store.get('instance#'+SPOT).rebalanceAt);assert.ok(!m.writes.some(x=>x.operation==='startExecution'))});
 await test('guard persists hard doom and requests preparation for holder',async()=>{const m=fixture({mode:production(),desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('origin-guard'),m,signal('EC2 Spot Instance Interruption Warning'));assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(m.store.get('instance#'+SPOT).interruptionAt);assert.ok(m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='prepare'))});
 await test('ready-check freshly attested Spot is read-only',async()=>{const m=fixture({mode:mode('spot-active'),desired:1,spots:[SPOT],holder:SPOT,ready:{[SPOT]:attestation(SPOT)}});const r=await replay(readDoc('ready-check'),m,input());assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.writes.length,0)});
 await test('expired ready never passes',async()=>{const ready=attestation(SPOT);ready.validUntil.N=String(fixed-1);const m=fixture({mode:mode('spot-active'),desired:1,spots:[SPOT],holder:SPOT,ready:{[SPOT]:ready}});const r=await replay(readDoc('ready-check'),m,input());assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('rate limit two moves in30min blocks third',async()=>{const m=fixture({mode:mode('spot-active'),desired:1,spots:[SPOT],ready:{[SPOT]:attestation(SPOT)},promotion:{pk:{S:'promotion'},times:{L:[{N:String(fixed-1000)},{N:String(fixed-2000)}]}}});const r=await replay(readDoc('origin-guard'),m,input({intent:'promote-spot',target:SPOT}));assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='associateAddress'))});
 await test('fresh doom after lease blocks promotion',async()=>{const m=fixture({mode:mode('spot-active'),desired:1,spots:[SPOT],ready:{[SPOT]:attestation(SPOT)},midHook:async(state,m)=>{if(state==='StableSnapshot')m.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},interruptionAt:{N:String(m.now)}})}});const r=await replay(readDoc('origin-guard'),m,input({intent:'promote-spot',target:SPOT}));assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='associateAddress'))});
 await test('lost association response reconciles holder without secondAssociate',async()=>{const m=fixture({mode:mode('failover-prep'),odState:'running',odPublic:true,holder:OD,ready:{[OD]:attestation(OD)},day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-600000)},starts:{N:'1'}}});const r=await replay(readDoc('origin-guard'),m,input({intent:'reconcile'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.store.get('promotion').holder.S,OD);assert.ok(!m.writes.some(x=>x.operation==='associateAddress'))});
 await test('A1 exact stoppedOD can be parked only after lost-holder proof',async()=>{const m=fixture({mode:mode('failover-prep'),holder:''});const r=await replay(readDoc('origin-guard'),m,input({intent:'promote-od-early'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'stopped');assert.equal(m.o.holder,OD)});
 await test('A1 cannot steal from a serving Spot',async()=>{const m=fixture({mode:mode('failover-prep'),holder:SPOT,spots:[SPOT],desired:1});const r=await replay(readDoc('origin-guard'),m,input({intent:'promote-od-early'}));assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='associateAddress'))});
 await test('good Spot wins before OD: no EIP steal and independent OD stop request',async()=>{const m=fixture({mode:mode('failover-prep'),holder:SPOT,spots:[SPOT],desired:1,odState:'running',odPublic:true,ready:{[SPOT]:attestation(SPOT),[OD]:attestation(OD)},instanceRecord:{pk:{S:'instance#'+SPOT},firstInServiceAt:{N:String(fixed-60001)}}});const r=await replay(readDoc('origin-guard'),m,input({intent:'promote-od'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.holder,SPOT);assert.ok(!m.writes.some(x=>x.operation==='associateAddress'));assert.ok(m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop'))});
 await test('cooldown persists60m then ends rather than waiting past45m execution timeout',async()=>{const m=fixture({mode:mode('od-active'),odState:'running',holder:OD,desired:1,spots:[SPOT],spotLaunchAt:fixed-3600000,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},launchWindowStart:{N:String(fixed-1000)},launchCount:{N:'3'},abandonCount:{N:'0'},launchFailures:{N:'3'},lastLaunchFailureAt:{N:String(fixed-500)}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.desired,0);assert.equal(Number(m.store.get('day#2026-10-21').cooldownUntil.N),fixed-500+3600000,'D3: 60 minutes after the last real launch failure');assert.ok(m.now-fixed<2700000)});
 await test('elapsed cooldown resumes Spot before21:00 and resets counts',async()=>{const m=fixture({mode:mode('od-active'),odState:'running',holder:OD,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},cooldownUntil:{N:String(fixed-1)},launchWindowStart:{N:String(fixed-3600000)},launchCount:{N:'3'}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.desired,1);assert.equal(m.store.get('day#2026-10-21').cooldownUntil.N,'0')});
 await test('successful failback refreshes OD rollback attestation and stops OD only after Spot e2e',async()=>{const m=fixture({mode:mode('od-active'),odState:'running',odPublic:true,holder:OD,spots:[SPOT],desired:1,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'0'}},instanceRecord:{pk:{S:'instance#'+SPOT},firstInServiceAt:{N:String(fixed-900001)}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.holder,SPOT);assert.equal(m.o.odState,'stopped');const stop=m.calls.findIndex(x=>x.state==='StopOd'),smoke=m.calls.findIndex(x=>x.state==='FailbackE2e');assert.ok(stop>smoke)});
 await test('failed failback e2e restores OD once then still reportsFAIL',async()=>{const m=fixture({mode:mode('od-active'),odState:'running',odPublic:true,holder:OD,spots:[SPOT],desired:1,commandFailAt:['FailbackE2e'],day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'0'}},instanceRecord:{pk:{S:'instance#'+SPOT},firstInServiceAt:{N:String(fixed-900001)}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'FAIL');assert.equal(m.o.holder,OD);assert.equal(m.o.odState,'running');assert.ok(!m.writes.some(x=>x.operation==='stopInstances'));assert.ok(Number(m.store.get('day#2026-10-21').failbackBanUntil.N)>fixed)});
 await test('exact OD state-change requests stop for stray running host',async()=>{const md=production();md.state.S='off';const m=fixture({mode:md,odState:'running',odPublic:true});const r=await replay(readDoc('origin-guard'),m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-event-0001',source:'aws.ec2','detail-type':'EC2 Instance State-change Notification',detail:{'instance-id':OD,state:'running'}}});assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop'));assert.ok(!m.writes.some(x=>x.operation==='startInstances'))});
 await test('launch abandon count recognizes lowercase StatusMessage on exact ASG',async()=>{const md=production();md.state.S='od-active';const m=fixture({mode:md,odState:'running'});const r=await replay(readDoc('origin-guard'),m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-event-0001',source:'aws.autoscaling','detail-type':'EC2 Instance Launch Unsuccessful',detail:{AutoScalingGroupName:vars.asg_name,StatusMessage:'Lifecycle action was abandoned by hook',Cause:'instance launch failed'}}});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('day#2026-10-21').abandonCount.N,'1')});
 await test('caught lost lease during preparation has bounded cleanup and no hotloop',async()=>{const m=fixture({mode:mode('spot-active'),holder:'',midHook:async(state,m)=>{if(state==='FenceEnableOdPublic')m.store.get('lock#runtime').owner.S='FOREIGN'}});const r=await replay(readDoc('od-standby'),m,operatorPrepare('none'),300);assert.equal(r.status,'FAIL');assert.ok(m.trace.length<150);assert.ok(!m.writes.some(x=>x.operation==='startInstances'))});
 await test('completed day-close duplicate cannot change off mode',async()=>{const m=fixture({mode:mode('off')});m.store.set('run#day-close#manual-extra',{pk:{S:'run#day-close#manual-extra'}});const r=await replay(readDoc('day-close'),m,input({rdsStop:'self',parkEip:'od'}));assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'off');assert.equal(m.writes.length,0)});
 await test('OD active supervise refreshes genuine readiness attestation',async()=>{const m=fixture({mode:mode('od-active'),holder:OD,odState:'running',day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-100000)}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(Number(m.store.get('ready#'+OD).validUntil.N)>fixed);assert.ok(m.writes.some(x=>x.operation==='sendCommand'))});
 await test('fresh07:55 Spot proof makes08tick read-only',async()=>{const md=production();const m=fixture({mode:md,desired:1,spots:[SPOT],holder:SPOT,ready:{[SPOT]:attestation(SPOT)}});const r=await replay(readDoc('origin-guard'),m,{trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.writes.length,0)});
 await test('fresh07:55 OD proof makes08tick read-only',async()=>{const md=production();md.state.S='od-active';const m=fixture({mode:md,odState:'running',holder:OD,ready:{[OD]:attestation(OD)},day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)}}});const r=await replay(readDoc('origin-guard'),m,{trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.writes.length,0)});
 await test('morning interruption can refresh current OD at07:55 without claimingSpot',async()=>{const now=Date.parse('2026-10-21T22:15:00.000Z'),md=mode('off');md.scope.S='production';delete md.armedUntil;const m=fixture({now,mode:md,midHook:async(state,m)=>{if(state==='RefreshSnapshot'){m.o.holder=OD;m.o.odState='running';m.o.odPublic=true;m.store.get('mode').state.S='od-active';}}});const r=await replay(readDoc('day-open'),m,{trigger:'scheduler',scheduledTime:new Date(now).toISOString()});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.holder,OD);assert.ok(Number(m.store.get('ready#'+OD).validUntil.N)>Date.parse('2026-10-21T23:00:00.000Z'))});
 await test('open-missed stillFAIL but genuineOD55proof can support08ready',async()=>{const now=Date.parse('2026-10-21T22:15:00.000Z'),md=mode('off');md.scope.S='production';delete md.armedUntil;const m=fixture({now,mode:md,spotNeverReady:true,childPrepareOd:true});const r=await replay(readDoc('day-open'),m,{trigger:'scheduler',scheduledTime:new Date(now).toISOString()},1500);assert.equal(r.status,'FAIL',m.trace.join(','));assert.equal(m.o.holder,OD);assert.ok(Number(m.store.get('ready#'+OD).validUntil.N)>Date.parse('2026-10-21T23:00:00.000Z'))});
 await test('cooldown cannot scale-in Spot until re-IP is actually present',async()=>{const m=fixture({mode:mode('od-active'),odState:'running',holder:OD,desired:1,spots:[SPOT],spotNoPublic:true,spotLaunchAt:fixed-3600000,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},launchWindowStart:{N:String(fixed-1000)},launchCount:{N:'3'},abandonCount:{N:'0'},launchFailures:{N:'3'}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'))});
 await test('unknown event source cannot request manual-child prepare',async()=>{const m=fixture({mode:production(),holder:'',spots:[SPOT],desired:1});const r=await replay(readDoc('origin-guard'),m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-evil',source:'evil','detail-type':'garbage',detail:{}}});assert.equal(r.status,'PASS');assert.equal(m.writes.length,0)});
 await test('foreign ECS cluster event cannot request manual-child prepare',async()=>{const m=fixture({mode:production(),holder:'',spots:[SPOT],desired:1});const r=await replay(readDoc('origin-guard'),m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-foreign',source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:'arn:aws:ecs:ap-northeast-1:111111111111:cluster/foreign',group:'service:ec-portfolio-demo-api',lastStatus:'STOPPED'}}});assert.equal(r.status,'PASS');assert.equal(m.writes.length,0)});
 await test('missing event id is rejected before any runtime write',async()=>{const m=fixture({mode:production(),holder:''});const r=await replay(readDoc('origin-guard'),m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{source:'aws.ec2','detail-type':'EC2 Spot Instance Interruption Warning',detail:{'instance-id':SPOT}}});assert.equal(r.error,'BadInput');assert.equal(m.writes.length,0)});
 await test('RDS actual elapsed20min bound cannot be extended by slow API',async()=>{const m=fixture({dbStatus:'stopped',rdsNeverReady:true,midHook:async(st,m)=>{if(st==='PollRds'){m.now+=1200001;m.o.dbStatus='available'}}});const r=await replay(readDoc('day-open'),m,input());assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'))});
 await test('OD readiness late result never becomes ready attestation',async()=>{const m=fixture({mode:mode('spot-active'),holder:'',midHook:async(st,m)=>{if(st==='OdReadinessRead')m.now+=1200001}});const r=await replay(readDoc('od-standby'),m,operatorPrepare('none'));assert.equal(r.status,'FAIL');assert.ok(!m.store.has('ready#'+OD));assert.ok(!m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od'))});
 await test('production close verification deadline cannot wrap at midnight',async()=>{const now=Date.parse('2026-10-21T13:00:00.000Z'),md=mode('spot-active');md.scope.S='production';delete md.armedUntil;const m=fixture({now,mode:md,odState:'running',desired:1,spots:[SPOT],holder:SPOT,dbStatus:'stopping',midHook:async(st,m)=>{if(st==='ReadNightRds')m.now=Date.parse('2026-10-21T15:01:00.000Z')}});const r=await replay(readDoc('day-close'),m,{trigger:'scheduler',scheduledTime:new Date(now).toISOString(),rdsStop:'schedule',parkEip:'od'});assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded');assert.ok(!m.trace.includes('OffMode'))});
 await test('approval revoked during degraded cleanup is bounded and cannot loop',async()=>{const m=fixture({mode:mode('spot-active'),holder:'',failAt:'SetDesiredSha',midHook:async(st,m)=>{if(st==='MarkDegraded')m.store.get('mode').enabled.BOOL=false}});const r=await replay(readDoc('od-standby'),m,operatorPrepare('none'),300);assert.equal(r.status,'FAIL');assert.ok(m.trace.length<150)});
 await test('expired lost-response holder proof delegates fresh smoke without claiming recovered mode',async()=>{const old=attestation(OD);old.validUntil.N=String(fixed-1);const m=fixture({mode:mode('failover-prep'),holder:OD,odState:'running',ready:{[OD]:old},day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-60000)},starts:{N:'1'}}});const r=await replay(readDoc('origin-guard'),m,input({intent:'reconcile'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'failover-prep');assert.ok(!m.writes.some(x=>x.operation==='associateAddress'));assert.ok(m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='observed-holder-proof-expired'))});
 await test('fresh observed OD host proof requests immediate guarded mode reconciliation',async()=>{const m=fixture({mode:mode('failover-prep'),holder:OD,odState:'running',day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise',reason:'observed-holder-proof-expired'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(Number(m.store.get('ready#'+OD).validUntil.N)>fixed);assert.ok(m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od'));assert.ok(!m.writes.some(x=>x.operation==='startInstances'))});
 // A tick while a prepare boots the OD the address is parked on (12-07): no proof request and no recovery until a proof of this
 // start exists or the prepare can no longer write. failback and degraded keep their recovery proof.
 await test('A-4: a prepare booting its OD under the parked address gets no recovery proof request',async()=>{for(const start of [odRunningEvent(),input({intent:'reconcile'})]){const m=bootingOd();const r=await replay(readDoc('origin-guard'),m,start);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.trace.at(-1),'PrepareOwnsOd');assert.equal(m.writes.length,0);assert.ok(!m.store.has('lock#runtime'))}});
 await test('A-4: an unexpired proof older than the start does not let a tick recover the OD',async()=>{const m=bootingOd({readyAt:fixed-180000});const r=await replay(readDoc('origin-guard'),m,odRunningEvent());assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.trace.at(-1),'PrepareOwnsOd');assert.ok(!m.trace.includes('RecoverObserved'));assert.equal(m.writes.length,0)});
 await test('A-4: an address parked on the stopped OD is left to the prepare',async()=>{const m=bootingOd({ago:30000,odState:'stopped'});const r=await replay(readDoc('origin-guard'),m,input({intent:'reconcile'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.trace.at(-1),'PrepareOwnsOd');assert.equal(m.writes.length,0)});
 await test('A-4: a proof of this start keeps the recovery proof once it expires',async()=>{const m=bootingOd({ago:1500000,readyAt:fixed-1200000});const r=await replay(readDoc('origin-guard'),m,odRunningEvent());assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(!m.trace.includes('PrepareOwnsOd'));assert.ok(proofRequested(m));assert.equal(m.store.get('mode').state.S,'failover-prep')});
 await test('A-4: past the orphan window an unproved OD holder gets the recovery proof',async()=>{const m=bootingOd({ago:QUIESCE});const r=await replay(readDoc('origin-guard'),m,odRunningEvent());assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(!m.trace.includes('PrepareOwnsOd'));assert.ok(proofRequested(m))});
 await test('A-4: with no start recorded today the OD holder is not recovered, even on an unexpired proof',async()=>{for(const [readyAt,drop] of [[fixed-120000,'day'],[fixed-120000,'start'],[fixed-86400000,'day']])for(const start of [odRunningEvent(),input({intent:'reconcile'})]){const m=bootingOd({readyAt});if(drop==='day')m.store.delete('day#2026-10-21');else{const d=m.store.get('day#2026-10-21');delete d.odStartedAt;delete d.odDeadline}const r=await replay(readDoc('origin-guard'),m,start);assert.equal(r.status,'FAIL');assert.equal(r.error,'Runtime.ManualRecovery',m.trace.join(','));assert.equal(m.writes.length,0);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.ok(!m.trace.includes('RecoverObserved'))}});
 await test('A-4: failback keeps the recovery proof',async()=>{const m=bootingOd({state:'failback'});const r=await replay(readDoc('origin-guard'),m,odRunningEvent());assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(!m.trace.includes('PrepareOwnsOd'));assert.ok(proofRequested(m))});
 // A failback child leaves the OD to its parent (A-3): no StopPreparedOd grandchild racing the parent's lease, and the OD stays
 // there for RestoreRequest. A parent that ends before its StopOd leaves a running OD in spot-active, which the next tick stops.
 await test('A-3: a failback child leaves the running OD to its parent, and a tick in the parent window leaves it too',async()=>{const m=failbackChild();const r=await replay(readDoc('origin-guard'),m,failbackInput());assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.holder,SPOT);assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(m.o.odState,'running');assert.ok(!m.writes.some(x=>x.operation==='startExecution'));assert.ok(!m.trace.includes('StopPreparedOd'));
  const n=m.writes.length,t=await replay(readDoc('origin-guard'),m,input({intent:'reconcile',scheduledTime:'manual-after-failback'}));assert.equal(t.status,'PASS',m.trace.join(','));assert.equal(m.trace.at(-1),'FailbackOwnsOd');assert.equal(m.writes.length,n);assert.equal(m.o.odState,'running')});
 await test('A-3: past the window of a failback parent that ended early, the next tick stops the OD',async()=>{const m=failbackChild({until:fixed-1});const r=await replay(readDoc('origin-guard'),m,failbackInput());assert.equal(r.status,'PASS',m.trace.join(','));const n=m.writes.length,t=await replay(readDoc('origin-guard'),m,input({intent:'reconcile',scheduledTime:'manual-after-failback'}));assert.equal(t.status,'PASS',m.trace.join(','));assert.ok(!m.trace.includes('FailbackOwnsOd'));assert.ok(odStopRequested(m,n))});
 for(const at of ['ReadFailbackAddress','FailbackE2eRead'])await test('A-3: a live failback parent keeps its OD when a tick arrives at '+at,async()=>{const p=failbackParent(at);const r=await replay(readDoc('od-standby'),p.m,failbackParentInput(),3000,'parent');assert.equal(r.status,'PASS',p.m.trace.join(','));assert.deepEqual(p.tick,{status:'PASS',last:'FailbackOwnsOd',writes:0,stop:false,od:'running'});assert.equal(p.m.o.holder,SPOT);assert.equal(p.m.o.odState,'stopped');const stop=p.m.calls.findIndex(x=>x.state==='StopOd'),smoke=p.m.calls.findIndex(x=>x.state==='FailbackE2e');assert.ok(smoke>=0&&stop>smoke);const run=[...p.m.store.entries()].find(([k])=>k.startsWith('run#od-standby#'))[1];assert.equal(p.m.store.get('day#2026-10-21').failbackUntil.N,run.writeUntil.N)});
 await test('A-3: a supervise in the failback window leaves the OD and the lease alone; past it, it refreshes the Spot holder',async()=>{for(const [until,owned] of [[fixed+1800000,true],[fixed-1,false]]){const md=fixture().store.get('mode');md.state.S='spot-active';md.scope.S='production';delete md.armedUntil;const m=fixture({mode:md,holder:SPOT,spots:[SPOT],desired:1,odState:'running',odPublic:false,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'1'},failbackUntil:{N:String(until)}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(m.trace.at(-1)==='FailbackOwnsOd',owned,m.trace.join(','));if(owned){assert.equal(r.status,'PASS');assert.equal(m.writes.length,0)}else assert.ok(m.trace.includes('RefreshSpotPath'))}});
 await test('A-3: a promotion to Spot in failback that is not the failback child still stops the OD',async()=>{const m=failbackChild();const r=await replay(readDoc('origin-guard'),m,input({intent:'promote-spot',target:SPOT}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'spot-active');assert.ok(odStopRequested(m))});
 await test('caught Associate response loss recovers degraded through fresh endToEnd proof after30min',async()=>{const m=await caughtResponseLossFixture();let before=m.writes.length;let r=await replay(readDoc('origin-guard'),m,input({intent:'reconcile',scheduledTime:'manual-recovery-after30min'}));assert.equal(r.status,'PASS',m.trace.join(','));const request=m.writes.slice(before).find(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='observed-holder-proof-expired');assert.ok(request);assert.equal(m.store.get('mode').state.S,'degraded');m.o.childNoChange=true;const proofInput=JSON.parse(request.args.Input);r=await replay(readDoc('od-standby'),m,proofInput);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('ready#'+OD).proofKind.S,'recovery-endToEnd');assert.ok(m.calls.some(x=>x.state==='SuperviseOdReadiness'&&x.args.Parameters.checkMode[0]==='endToEnd'));assert.equal(m.store.get('mode').state.S,'degraded');r=await replay(readDoc('origin-guard'),m,input({intent:'promote-od',scheduledTime:'manual-recovery-commit'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.calls.filter(x=>x.state==='Associate').length,1);assert.ok(!m.writes.some(x=>['startInstances','modifyNetworkInterfaceAttribute'].includes(x.operation)))});
 await test('degraded recovery CF failure never commits mode or renews ready',async()=>{const m=await caughtResponseLossFixture();m.o.commandFailAt=['SuperviseOdReadiness'];const before=m.writes.length,r=await replay(readDoc('od-standby'),m,input({action:'supervise',reason:'observed-holder-proof-expired'}));assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded');assert.ok(!m.writes.slice(before).some(x=>x.operation==='startExecution'));assert.ok(Number(m.store.get('ready#'+OD).validUntil.N)<m.now)});
 await test('degraded without guard recovery reason keeps stray-stop priority',async()=>{const m=await caughtResponseLossFixture();const before=m.writes.length,r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'stopped');assert.ok(m.writes.slice(before).some(x=>x.operation==='stopInstances'));assert.ok(!m.writes.slice(before).some(x=>x.operation==='sendCommand'))});
 await test('degraded missing original OD deadline cannot use recovery exception',async()=>{const m=await caughtResponseLossFixture();m.store.delete('day#2026-10-21');const before=m.writes.length,r=await replay(readDoc('od-standby'),m,input({action:'supervise',reason:'observed-holder-proof-expired'}));assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'stopped');assert.ok(!m.writes.slice(before).some(x=>x.operation==='sendCommand'))});
 await test('production day-close self RDS stop rejected before writes'    ,async()=>{const md=mode('spot-active');md.scope.S='production';delete md.armedUntil;const m=fixture({mode:md,odState:'running',desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('day-close'),m,input({rdsStop:'self',parkEip:'od'}));assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0)});
 await test('standby-hold cannot block OD StopInstances',async()=>{const m=fixture({mode:mode('degraded'),hold:true,odState:'running',odPublic:true});const r=await replay(readDoc('od-standby'),m,guardStopAt('hold'));assert.equal(m.o.odState,'stopped');assert.ok(m.writes.some(x=>x.operation==='stopInstances'));assert.equal(r.status,'FAIL');assert.equal(m.o.odPublic,true)});
 await test('standby-hold cannot block day-close OD stop',async()=>{const m=fixture({mode:mode('spot-active'),hold:true,odState:'running',odPublic:true,desired:1,spots:[SPOT],holder:SPOT});const r=await replay(readDoc('day-close'),m,input({rdsStop:'self',parkEip:'od'}));assert.equal(m.o.odState,'stopped');assert.ok(m.writes.some(x=>x.operation==='stopInstances'));assert.equal(r.status,'FAIL')});
 await test('first host health failure records only and never cold-boots OD',async()=>{const m=fixture({mode:mode('spot-active'),desired:1,spots:[SPOT],holder:SPOT,commandFailAt:['RefreshSpotSmoke']});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'FAIL');assert.equal(m.store.get('instance#'+SPOT).healthFailures.N,'1');assert.ok(!m.writes.some(x=>x.operation==='startInstances'||x.operation==='startExecution'))});
 await test('second consecutive host health failure requests prepare once',async()=>{const m=fixture({mode:mode('spot-active'),desired:1,spots:[SPOT],holder:SPOT,commandFailAt:['RefreshSpotSmoke'],instanceRecord:{pk:{S:'instance#'+SPOT},healthFailures:{N:'1'}}});const r=await replay(readDoc('od-standby'),m,input({action:'supervise'}));assert.equal(r.status,'FAIL');assert.equal(m.store.get('instance#'+SPOT).healthFailures.N,'2');assert.equal(m.writes.filter(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='health-failed-twice').length,1)});
 for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States))if(st.Type==='Task'&&st.Resource.includes('aws-sdk:')&&!/:(get|describe|list|transactWriteItems)/i.test(st.Resource))await test('direct-redrive/'+name+'/'+n,async()=>{await assert.rejects(()=>transform(st.Arguments,{writeUntil:fixed+10000,target:SPOT,states:{context:{Execution:{RedriveCount:1}}}},fixed),e=>e.code==='D3141'&&/Redriven/.test(e.message))});
}

// The On-Demand boot race. Scripted invocations follow the ssm_runtime.py main() contract; a real invocation shape is NOT VERIFIED.
export const notReady=(code='convergence-in-progress')=>({Status:'Failed',ResponseCode:75,StandardOutputContent:'NOT_READY '+code+'\n',StandardErrorContent:'failed to run commands: exit status 75'});
export const readyResult=()=>({Status:'Success',ResponseCode:0,StandardOutputContent:'{"result": "PASS"}\n'});
export const hostFailure=(code=1,output='')=>({Status:'Failed',ResponseCode:code,StandardOutputContent:output,StandardErrorContent:'FAIL fixed-code'});
export const prepareFixture=(script,extra={})=>{const md=fixture().store.get('mode');md.state.S='spot-active';return fixture({mode:md,holder:'',invocations:{OdReadinessRead:script},...extra})};
// A prepare as each definition starts it (Build.child: manual-<execution ARN>-<state>), and as an operator does (P3-c9).
export const childTime=(machine,execution,state)=>`manual-arn:aws:states:ap-northeast-1:111111111111:execution:ec-portfolio-demo-${machine}:${execution}-${state}`;
export const guardPrepareAt=execution=>({trigger:'manual',scheduledTime:childTime('origin-guard',execution,'Prepare'),action:'prepare',reason:'guard-signal'});
export const operatorPrepare=(expectedHolder,scheduledTime='manual-operator')=>({trigger:'manual',scheduledTime,action:'prepare',expectedHolder});
export const prepareInput=()=>guardPrepareAt('boot-race');
// A stop as origin-guard starts it, and as an operator does (#220).
export const guardStopAt=(execution,reason='guard-signal')=>({trigger:'manual',scheduledTime:childTime('origin-guard',execution,reason==='guard-signal'?'StopStray':'StopPreparedOd'),action:'stop',reason});
export const operatorStop=(expectedHolder,scheduledTime='manual-operator-stop')=>({trigger:'manual',scheduledTime,action:'stop',expectedHolder});
export const sent=(m,state='OdReadiness')=>m.calls.filter(x=>x.state===state).length;
export const afterFirstRead=(fn)=>{let reads=0;return async(state,m)=>{if(state==='OdReadinessRead'&&++reads===1)fn(m)}};
async function bootRaceTests(test,armMode){
 const doc=()=>readDoc('od-standby');const run=(m,limit=1500)=>replay(doc(),m,prepareInput(),limit);
 const noProof=(r,m)=>{assert.equal(r.status,'FAIL',m.trace.join(','));assert.ok(!m.store.has('ready#'+OD));assert.ok(!m.writes.some(x=>x.operation==='associateAddress'||(x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od')))};
 const oneBoot=(m)=>{assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1);assert.equal(m.store.get('day#2026-10-21').starts.N,'1')};
 await test('boot race: activating -> activating -> success attests and promotes once',async()=>{const m=prepareFixture([notReady(),notReady(),readyResult()]);const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(sent(m),3);oneBoot(m);assert.equal(m.o.holder,OD);assert.ok(m.store.has('ready#'+OD));assert.equal(m.writes.filter(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od').length,1)});
 await test('boot race: a queued start job is the same bounded wait',async()=>{const m=prepareFixture([notReady('convergence-start-queued'),notReady(),readyResult()]);const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(sent(m),3)});
 await test('boot race: every re-send passes its own fence',async()=>{const m=prepareFixture([notReady(),notReady(),readyResult()]);await run(m);const at=m.trace.flatMap((x,i)=>x==='OdReadiness'?[i]:[]);assert.equal(at.length,3);for(const i of at)assert.equal(m.trace[i-1],'FenceOdReadiness');const fence=doc().States.FenceOdReadiness.Arguments.TransactItems;assert.ok(fence.some(x=>x.ConditionCheck?.Key.pk.S==='maintenance'));assert.equal(fence.find(x=>x.ConditionCheck?.Key.pk.S==='mode').ConditionCheck.ExpressionAttributeValues[':s0'].S,'failover-prep');assert.ok(fence.some(x=>x.Update?.Key.pk.S==='lock#runtime'))});
 await test('boot race: activating until the recheck limit fails with no proof and no second boot',async()=>{const m=prepareFixture([notReady()]);const r=await run(m);noProof(r,m);assert.equal(sent(m),25);oneBoot(m);assert.equal(m.store.get('mode').state.S,'degraded')});
 await test('boot race: the recheck limit fits inside the boot deadline',async()=>{const d=doc().States;const wait=d.OdReadinessRecheckWait.Seconds+d.OdReadinessWait.Seconds;assert.equal(wait,40);assert.ok(24*wait<1200);assert.match(d.OdReadinessChoice.Choices[2].Condition,/\$odReadinessRechecks<24 and \$millis\(\)<\$odBootAt\+1200000/);assert.match(d.OdReadinessRecheckGate.Choices[0].Condition,/\$millis\(\)<\$odBootAt\+1200000/)});
 await test('boot race: slow reads hit the absolute boot deadline first',async()=>{let boot;const m=prepareFixture([notReady()],{midHook:async(state,m)=>{if(state==='StartOd')boot=m.now;if(state==='OdReadinessRead')m.now+=120000}});const r=await run(m);noProof(r,m);assert.ok(sent(m)<25&&sent(m)>1);const last=m.calls.findLast(x=>x.state==='OdReadiness');assert.ok(m.now>=boot+1200000);assert.ok(last);oneBoot(m)});
 await test('boot race: a wait crossing the deadline sends nothing more',async()=>{let boot,reads=0;const m=prepareFixture([notReady()],{midHook:async(state,m)=>{if(state==='StartOd')boot=m.now;if(state==='OdReadinessRead'&&++reads===1)m.now=boot+1200000-5000}});const r=await run(m);noProof(r,m);assert.equal(sent(m),1);assert.ok(m.trace.includes('OdReadinessRecheckGate'))});
 await test('boot race: success after the deadline is still a failure',async()=>{let boot,reads=0;const m=prepareFixture([notReady(),readyResult()],{midHook:async(state,m)=>{if(state==='StartOd')boot=m.now;if(state==='OdReadinessRead'&&++reads===2)m.now=boot+1200001}});const r=await run(m);noProof(r,m);assert.equal(sent(m),2)});
 await test('boot race: success on the last allowed recheck stays inside the workflow timeout',async()=>{const seconds=Number(fs.readFileSync(path.join(here,'../runtime_orchestration.tf'),'utf8').match(/definition\s+= "od-standby\.asl\.json"\s+timeout_seconds = (\d+)/)[1]);assert.equal(seconds,2700);const m=prepareFixture([...Array(24)].map(()=>notReady()).concat([readyResult()]));const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(sent(m),25);assert.ok(m.now-fixed<seconds*1000)});
 await test('boot race: activating -> failed fails at once',async()=>{const m=prepareFixture([notReady(),hostFailure()]);const r=await run(m);noProof(r,m);assert.equal(sent(m),2)});
 for(const[label,result]of[['not started',hostFailure(1)],['no evidence this boot',hostFailure(1)],['API not up',hostFailure(1)],['Docker, Valkey or TLS failed',hostFailure(1)],['unexpected shape',hostFailure(1)],['exit 75 without the fixed output',hostFailure(75,'other')],['exit 75 with no output',hostFailure(75)],['the fixed output with another exit code',hostFailure(1,'NOT_READY convergence-in-progress')],['an unknown NOT_READY code',hostFailure(75,'NOT_READY other')],['exit 75 with a timed out status',{...notReady(),Status:'TimedOut'}],['exit 75 with a cancelled status',{...notReady(),Status:'Cancelled'}],['the fixed output with Success',{...notReady(),Status:'Success'}],['agent never ran it',{Status:'Failed',ResponseCode:-1}],['delivery timed out',{Status:'DeliveryTimedOut',ResponseCode:-1}]])
  await test('boot race: no recheck for '+label,async()=>{const m=prepareFixture([result]);const r=await run(m);noProof(r,m);assert.equal(sent(m),1);assert.ok(!m.trace.includes('OdReadinessRecheck'));oneBoot(m)});
 for(const[label,state,error]of[['SendCommand failure','OdReadiness','Ssm.InvalidInstanceIdException'],['SendCommand AccessDenied','OdReadiness','Ssm.AccessDeniedException'],['read AccessDenied','OdReadinessRead','Ssm.AccessDeniedException'],['read communication error','OdReadinessRead','States.TaskFailed'],['missing invocation','OdReadinessRead','Ssm.InvocationDoesNotExistException']])
  await test('boot race: no recheck for '+label,async()=>{const m=prepareFixture([notReady()],{failAt:state,error});const r=await run(m);noProof(r,m);assert.equal(sent(m),1);assert.ok(!m.trace.includes('OdReadinessRecheck'))});
 await test('boot race: an SSM failure on a re-send is not retried',async()=>{let sends=0;const m=prepareFixture([notReady()],{midHook:async(state,m)=>{if(state==='OdReadiness'&&++sends===2){m.o.failAt='OdReadiness';m.o.error='Ssm.AccessDeniedException'}}});const r=await run(m);noProof(r,m);assert.equal(sent(m),2)});
 await test('boot race: the document version absent fails closed',async()=>{const m=prepareFixture([readyResult()],{documentsAt:2});const r=await run(m);noProof(r,m);assert.equal(sent(m),1)});
 for(const[label,change]of[['arming released',m=>{m.store.get('mode').enabled.BOOL=false}],['approval replaced',m=>{m.store.get('mode').approvalRef.S='OTHER'}],['arming expired',m=>{m.store.get('mode').armedUntil.S=new Date(fixed-1).toISOString()}],['maintenance on',m=>{m.store.set('maintenance',{pk:{S:'maintenance'}})}],['lease taken',m=>{m.store.get('lock#runtime').owner.S='FOREIGN'}],['lease token replaced',m=>{m.store.get('lock#runtime').lockToken.S='FOREIGN'}],['lease expired',m=>{m.store.get('lock#runtime').expiresAt.N=String(fixed-1)}],['mode left failover-prep',m=>{m.store.get('mode').state.S='degraded'}],['day-close started',m=>{m.store.get('mode').state.S='day-close'}]])
  await test('boot race: '+label+' stops the re-send',async()=>{const m=prepareFixture([notReady(),readyResult()],{midHook:afterFirstRead(change)});const r=await run(m);noProof(r,m);assert.equal(sent(m),1);oneBoot(m)});
 await test('boot race: a duplicate execution and a live lease write nothing',async()=>{const a=prepareFixture([notReady()]);{const k='run#od-standby#'+prepareInput().scheduledTime;a.store.set(k,{pk:{S:k}})};let r=await run(a);assert.equal(r.status,'FAIL');assert.equal(a.writes.length,0);const b=prepareFixture([notReady()],{lock:{pk:{S:'lock#runtime'},owner:{S:'other-execution'},lockToken:{S:'other'},expiresAt:{N:String(fixed+9999999)}}});r=await run(b);assert.equal(r.status,'FAIL');assert.equal(b.writes.length,0);assert.equal(b.store.get('lock#runtime').owner.S,'other-execution')});
 await test('boot race: a redriven re-send is refused by its argument guard',async()=>{await assert.rejects(()=>transform(doc().States.OdReadiness.Arguments,{writeUntil:fixed+10000,liveSha:'a'.repeat(40),tdArn:TD,states:{context:{Execution:{RedriveCount:1}}}},fixed),e=>e.code==='D3141')});
 await test('boot race: after the limit the next tick only requests the stop',async()=>{const m=prepareFixture([notReady()]);await run(m);assert.equal(m.store.get('mode').state.S,'degraded');assert.ok(!m.store.has('lock#runtime'));const before=m.writes.length,r=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-boot-race-tick',intent:'reconcile'});assert.equal(r.status,'PASS',m.trace.join(','));const added=m.writes.slice(before);assert.ok(added.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop'));assert.ok(!added.some(x=>['startInstances','associateAddress','sendCommand'].includes(x.operation)))});
 await test('boot race: only the first proof of a cold boot can wait',async()=>{for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States)){const text=JSON.stringify(st);const allowed=name==='od-standby'&&n==='OdReadinessChoice';assert.equal(text.includes('$commandCode=75'),allowed,n);assert.equal(text.includes('NOT_READY'),allowed,n)}});
 for(const[label,name,state,factory,input]of[['OdEndToEnd','od-standby','OdEndToEnd',()=>prepareFixture([readyResult()],{invocations:{OdEndToEndRead:[notReady()]}}),prepareInput()],['SuperviseOdReadiness','od-standby','SuperviseOdReadiness',()=>{const md=armMode();md.state.S='od-active';return fixture({mode:md,holder:OD,odState:'running',day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-100000)}},invocations:{SuperviseOdReadinessRead:[notReady()]}})},{trigger:'manual',scheduledTime:'manual-boot-race',action:'supervise'}],['SpotSmoke','day-open','SpotSmoke',()=>fixture({invocations:{SpotSmokeRead:[notReady()]}}),{trigger:'manual',scheduledTime:'manual-boot-race'}]])
  await test('boot race: '+label+' treats the transient code as a failure',async()=>{const m=factory();const r=await replay(readDoc(name),m,input,1500);assert.equal(r.status,'FAIL',m.trace.join(','));assert.equal(sent(m,state),1)});
 await test('document versions: every command pins the exact version of its document',async()=>{const found={[vars.od_readiness_document_name]:[],[vars.spot_smoke_document_name]:[]};for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States)){if(!st.Resource?.endsWith(':sendCommand'))continue;const document=Object.keys(found).find(d=>st.Arguments.DocumentName.includes('"'+d+'"'));assert.ok(document,n);found[document].push(name+'/'+n);assert.equal(st.Arguments.DocumentVersion,pinnedDocuments[document],n)}assert.deepEqual(found[vars.od_readiness_document_name].sort(),['day-open/MorningOdReadiness','od-standby/OdEndToEnd','od-standby/OdReadiness','od-standby/RefreshOdReadiness','od-standby/RestoreOdEndToEnd','od-standby/SuperviseOdReadiness']);assert.deepEqual(found[vars.spot_smoke_document_name].sort(),['day-open/RefreshReadySmoke','day-open/SpotEndToEnd','day-open/SpotSmoke','od-standby/FailbackE2e','od-standby/FailbackSmoke','od-standby/RefreshSpotSmoke']);for(const name of names){const text=JSON.stringify(readDoc(name));assert.ok(!text.includes('$LATEST')&&!text.includes('$DEFAULT'),name);assert.ok(!text.includes('"DocumentVersion":"1"'),name)}});
 await test('boot race: no Spot or host EIP path appears while waiting',async()=>{const m=prepareFixture([notReady()]);await run(m);assert.ok(!m.writes.some(x=>['associateAddress','setDesiredCapacity'].includes(x.operation)));for(const name of names)if(name!=='origin-guard')for(const st of Object.values(readDoc(name).States))assert.ok(!st.Resource?.endsWith(':associateAddress'))});
}

// Two workflows on one store: origin-guard runs while od-standby holds the lease, on the real definitions. Time spent in the nested run is shared.
export const raceSpot='i-00000000000000002';
export const raceFixture=(script,hooks={},extra={})=>{const md=fixture().store.get('mode');md.state.S='spot-active';md.scope.S='production';delete md.armedUntil;const fired=new Set();
 return fixture({mode:md,holder:raceSpot,desired:1,spots:[raceSpot],childNoChange:true,instanceRecord:{pk:{S:'instance#'+raceSpot},firstInServiceAt:{N:String(fixed-3600000)}},ready:{[raceSpot]:{pk:{S:'ready#'+raceSpot},instanceId:{S:raceSpot},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},validUntil:{N:String(fixed+86400000)}}},invocations:{OdReadinessRead:script,OdEndToEndRead:[readyResult()]},
  midHook:async(state,m)=>{if(hooks[state]&&!fired.has(state)){fired.add(state);try{await hooks[state](m)}catch(e){m.hookError=e;throw e}}},...extra})};
export const guardRun=(m,input,execution='guard')=>replay(readDoc('origin-guard'),m,input,1500,execution);
export const guardSignal=(m,type,id=raceSpot)=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-'+type.replace(/ /g,'-'),source:'aws.ec2','detail-type':type,detail:{'instance-id':id}}});
export const leaseBusy=(r,m)=>{assert.equal(r.status,'FAIL');assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.at(-2),'BootstrapBusy',m.trace.slice(-3).join(','))};
export const guardPromote=(m)=>guardRun(m,{trigger:'manual',scheduledTime:'manual-race-promote',intent:'promote-od'},'guard-promote');
export const foreignLease=(m,ms)=>m.store.set('lock#runtime',{pk:{S:'lock#runtime'},owner:{S:'arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:guard'},lockToken:{S:'guard'},expiresAt:{N:String(m.now+ms)},writeUntil:{N:String(m.now+ms)},redriveCount:{N:'0'}});
async function leaseRaceTests(test){
 const od=vars.od_instance_id,dayKey='day#2026-10-21',input=()=>prepareInput(),run=async(m)=>{const r=await replay(readDoc('od-standby'),m,input(),1500);if(m.hookError)throw m.hookError;return r};
 const starts=m=>m.store.get(dayKey)?.starts?.N;const startCalls=m=>m.writes.filter(x=>x.operation==='startInstances').length;const lockOwner=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop();
 const requested=(m,from=0)=>m.writes.slice(from).filter(x=>x.operation==='startExecution').map(x=>JSON.parse(x.args.Input));
 const promoted=(m)=>{assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,od);assert.equal(m.calls.filter(x=>x.state==='Associate').length,1);assert.equal(startCalls(m),1);assert.equal(starts(m),'1');assert.equal(lockOwner(m),undefined)};
 const blocked=(m)=>async(r,before)=>{leaseBusy(r,m);assert.equal(m.writes.length,before);assert.equal(lockOwner(m),'test')};
 await test('lease race: interruption during the wait writes nothing, then OD promotes once the host is gone',async()=>{let held,record;const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const before=m.writes.length,now=m.now;await blocked(m)(await guardRun(m,guardSignal(m,'EC2 Spot Instance Interruption Warning')),before);record=m.store.get('instance#'+raceSpot).interruptionAt;held=lockOwner(m);m.now=now},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';assert.equal((await guardPromote(m)).status,'PASS',m.trace.join(','))}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(held,'test');assert.equal(record,undefined);promoted(m)});
 await test('lease race: a guard retry after the lease is released records the interruption and OD still promotes',async()=>{const m=raceFixture([notReady(),readyResult()],{ReadOdPromotion:async m=>{assert.equal((await guardRun(m,guardSignal(m,'EC2 Spot Instance Interruption Warning'))).status,'PASS',m.trace.join(','));assert.ok(m.store.get('instance#'+raceSpot).interruptionAt);assert.equal((await guardPromote(m)).status,'PASS',m.trace.join(','))}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m)});
 await test('lease race: a lost interruption with the host still InService aborts OD, and the next tick recovers once it goes',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now;leaseBusy(await guardRun(m,guardSignal(m,'EC2 Spot Instance Interruption Warning')),m);m.now=now},ReadOdPromotion:async m=>{assert.equal((await guardPromote(m)).status,'PASS',m.trace.join(','))}});await run(m);assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(m.o.holder,raceSpot);assert.ok(requested(m).some(x=>x.action==='stop'));assert.equal(m.calls.filter(x=>x.state==='Associate').length,0);m.o.odState='stopped';m.o.spots=[];m.o.holder='';m.now+=180000;const before=m.writes.length;assert.equal((await guardRun(m,{trigger:'manual',scheduledTime:'manual-race-tick',intent:'reconcile'})).status,'PASS');assert.deepEqual(requested(m,before).map(x=>x.action),['prepare'])});
 await test('lease race: a rebalance during the wait never boots or stops anything',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const before=m.writes.length,now=m.now;await blocked(m)(await guardRun(m,guardSignal(m,'EC2 Instance Rebalance Recommendation')),before);m.now=now},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m);assert.equal(m.store.get('instance#'+raceSpot).rebalanceAt,undefined)});
 await test('lease race: a Spot replaced during the wait only loses the launch count, and OD promotes',async()=>{const next='i-00000000000000003';const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now;m.o.holder='';m.o.spots=[next];const before=m.writes.length;await blocked(m)(await guardRun(m,{trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-launch',source:'aws.autoscaling','detail-type':'EC2 Instance Launch Successful',detail:{AutoScalingGroupName:vars.asg_name,EC2InstanceId:next}}}),before);m.now=now},ReadOdPromotion:async m=>{assert.equal((await guardPromote(m)).status,'PASS',m.trace.join(','))}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m);assert.equal(m.store.get(dayKey).launchCount,undefined)});
 await test('lease race: a tick during the wait is read-only and leaves the lease alone',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const before=m.writes.length,now=m.now;assert.equal((await guardRun(m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()})).status,'PASS',m.trace.slice(-3).join(','));assert.equal(m.writes.length,before);assert.equal(lockOwner(m),'test');m.now=now},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m)});
 await test('lease race: a Spot host failing while it holds the EIP moves only after the OD proof',async()=>{const m=raceFixture([notReady(),notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now,before=m.writes.length;m.store.get('ready#'+raceSpot).validUntil.N=String(m.now-1);const g=await guardRun(m,{trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-ecs',source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}}});assert.equal(g.status,'FAIL');assert.equal(m.trace.at(-2),'PromotionPolicy');assert.equal(m.writes.length,before);assert.equal(lockOwner(m),'test');assert.equal(m.o.holder,raceSpot);m.now=now},ReadOdPromotion:async m=>{assert.ok(m.store.has('ready#'+od));assert.equal(m.o.holder,raceSpot);await guardPromote(m)}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m)});
 await test('lease race: a healthy attested holder cannot be promoted back while the lease is held',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const before=m.writes.length,now=m.now;await blocked(m)(await guardRun(m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()}),before);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(m.o.holder,raceSpot);m.now=now},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m)});
 for(const[label,set,clear]of[['maintenance',m=>m.store.set('maintenance',{pk:{S:'maintenance'}}),m=>m.store.delete('maintenance')],['arming off',m=>{m.store.get('mode').enabled.BOOL=false},m=>{m.store.get('mode').enabled.BOOL=true}]])
  await test('lease race: '+label+' during the wait stops every write, keeps the lease, and the next tick starts nothing',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>set(m)},{holder:''});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(sent(m),1);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(lockOwner(m),'test');assert.equal(m.o.holder,'');assert.equal(m.o.odState,'running');assert.equal(starts(m),'1');assert.ok(!m.store.has('ready#'+od));clear(m);const before=m.writes.length;assert.equal((await guardRun(m,{trigger:'manual',scheduledTime:'manual-race-after',intent:'reconcile'})).status,'PASS');assert.equal(m.writes.length,before);assert.equal(lockOwner(m),'test')});
 await test('lease race: the lease outlives the whole wait',async()=>{const seconds=Number(fs.readFileSync(path.join(here,'../runtime_orchestration.tf'),'utf8').match(/definition\s+= "od-standby\.asl\.json"\s+timeout_seconds = (\d+)/)[1]),margin=Number(fs.readFileSync(path.join(here,'../runtime_orchestration.tf'),'utf8').match(/runtime_lease_margin_seconds = (\d+)/)[1]);assert.ok((seconds+margin)*1000-120000>1200000)});
 await test('lease race: a lease taken from this run ends in no adoption and no further send',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>foreignLease(m,600000)},{holder:''});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(sent(m),1);assert.equal(lockOwner(m),'guard');assert.equal(m.store.get('mode').state.S,'failover-prep')});
 await test('lease race: after the limit the lease is free, degraded, and a later run can still succeed',async()=>{const m=raceFixture([notReady()],{},{holder:'',spots:[],desired:0});let r=await run(m);assert.equal(r.status,'FAIL');assert.equal(sent(m),25);assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(lockOwner(m),undefined);assert.equal(starts(m),'1');let before=m.writes.length;m.now+=60000;await guardRun(m,{trigger:'manual',scheduledTime:'manual-race-tick-1',intent:'reconcile'});assert.deepEqual(requested(m,before).map(x=>x.action),['stop']);await replay(readDoc('od-standby'),m,guardStopAt('race'),1500,'stop');assert.equal(m.o.odState,'stopped');before=m.writes.length;m.now+=60000;await guardRun(m,{trigger:'manual',scheduledTime:'manual-race-tick-2',intent:'reconcile'});assert.deepEqual(requested(m,before).map(x=>x.action),['prepare']);m.o.invocations.OdReadinessRead=[readyResult()];m.o.midHook=async(state,m)=>{if(state==='ReadOdPromotion'&&!m.promotedOnce){m.promotedOnce=true;await guardRun(m,{trigger:'manual',scheduledTime:'manual-race-promote-2',intent:'promote-od'},'guard-promote')}};r=await replay(readDoc('od-standby'),m,guardPrepareAt('second'),1500,'second');assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(starts(m),'2');assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,od)});
 await test('lease race: a real SSM failure after waiting cleans up and frees the lease',async()=>{const m=raceFixture([notReady(),hostFailure()],{},{holder:''});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(lockOwner(m),undefined);assert.equal(startCalls(m),1)});
 await test('lease race: a duplicate prepare, event or stop during the wait writes nothing (the prepare and event end prepare-owned-by-peer)',async()=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now;for(const[name,request]of[['dup-prepare',guardPrepareAt('dup')],['dup-event',guardSignal(m,'EC2 Spot Instance Interruption Warning')],['dup-stop',guardStopAt('dup')]]){const before=m.writes.length;const r=await replay(readDoc('od-standby'),m,request,1500,name);if(name==='dup-stop')leaseBusy(r,m);else assert.equal(r.status==='PASS'&&m.trace.at(-1)==='PrepareOwnedByPeer',true,name+' '+m.trace.slice(-4).join(','));assert.equal(m.writes.length,before,name);assert.equal(lockOwner(m),'test');assert.equal(m.o.odState,'running')}m.now=now},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));promoted(m)});
 await test('lease collision: a brief guard lease at the re-acquire is waited out',async()=>{const m=raceFixture([readyResult()],{ReadSsmOnline:async m=>foreignLease(m,5000),ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});const r=await run(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.trace.filter(x=>x==='OdReadinessLeaseWait').length,1);promoted(m)});
 await test('lease collision: the lease never adopted, no send, bounded, and the run ends without touching it',async()=>{const m=raceFixture([readyResult()],{ReadSsmOnline:async m=>foreignLease(m,3600000)},{holder:''});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(sent(m),0);assert.equal(m.trace.filter(x=>x==='OdReadinessLeaseWait').length,5);assert.equal(lockOwner(m),'guard');assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(starts(m),'1');assert.ok(!m.store.has('ready#'+od))});
 await test('lease collision: when the lease ends just after the limit the run still cleans up',async()=>{const m=raceFixture([readyResult()],{ReadSsmOnline:async m=>foreignLease(m,120000)},{holder:''});m.o.midHook=(hook=>async(state,m)=>{await hook(state,m);if(state==='ReadFailureMode')m.store.delete('lock#runtime')})(m.o.midHook);const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(sent(m),0);assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(lockOwner(m),undefined);const before=m.writes.length;m.now+=60000;await guardRun(m,{trigger:'manual',scheduledTime:'manual-collision-tick',intent:'reconcile'});assert.deepEqual(requested(m,before).map(x=>x.action),['stop'])});
 for(const[label,change]of[['maintenance',m=>m.store.set('maintenance',{pk:{S:'maintenance'}})],['arming off',m=>{m.store.get('mode').enabled.BOOL=false}],['another mode',m=>{m.store.get('mode').state.S='degraded'}]])
  await test('lease collision: '+label+' while waiting is re-checked by every attempt',async()=>{const m=raceFixture([readyResult()],{ReadSsmOnline:async m=>{foreignLease(m,5000);change(m)}},{holder:''});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(sent(m),0);assert.ok(!m.store.has('ready#'+od));assert.equal(startCalls(m),1)});
 await test('lease collision: no other workflow can take the waiting path',async()=>{for(const name of names)for(const n of ['OdReadinessLeaseRetry','OdReadinessLeaseRetryChoice','OdReadinessLeaseWait'])assert.equal(n in readDoc(name).States,name==='od-standby',name+'/'+n)});
 await test('exit contract: no other command result branch accepts exit 75 or a NOT_READY line',async()=>{let checked=0;for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States)){if(!st.Resource?.endsWith(':sendCommand')||n==='OdReadiness')continue;const choice=readDoc(name).States[n+'Choice'];for(const output of ['NOT_READY convergence-in-progress','NOT_READY convergence-start-queued'])for(const status of ['Failed','Success']){const b={commandStatus:status,commandCode:75,commandOutput:output,polls:0,odBootAt:fixed,mode:{scope:{S:'rehearsal'},state:{S:'failover-prep'}},states:{context:{Execution:{StartTime:new Date(fixed).toISOString()}}}};for(const c of choice.Choices)assert.equal(await evaluate(c.Condition,b,fixed),false,name+'/'+n+'/'+c.Next);checked++}}assert.equal(checked,44)});
}

// REHEARSAL-20261129: the promote-od child aborts for a healthy Spot holder (spot-recovered) on the real origin-guard and
// od-standby definitions, one store and one clock. The parent ends SUCCEEDED only when the abort and the OD stop are done.
export const recoveredPromotion=(id,at=fixed-600000)=>({pk:{S:'promotion'},holder:{S:id},target:{S:id},at:{N:String(at)},day:{S:'2026-10-21'},dayMoves:{N:'1'},times:{L:[{N:String(at)}]},ttl:{N:String(Math.floor(at/1000)+172800)}});
export const stopChild=(m)=>replay(readDoc('od-standby'),m,guardStopAt('race','spot-recovered'),1500,'stop-child');
export const spotRecovered=async(doc,{stop=true,after,hook,promotion=recoveredPromotion(raceSpot),rehearsal=false}={})=>{
 const m=raceFixture([readyResult()],{ReadOdPromotion:async m=>{if(hook){await hook(m);return}const g=await guardPromote(m);assert.equal(g.status,'PASS',m.trace.join(','));assert.ok(m.trace.includes('AbortOdMode'),'the child aborts');if(stop)assert.equal((await stopChild(m)).status,'PASS',m.trace.join(','));if(after)await after(m)}},{promotion,...(rehearsal?{mode:rehearsalMode('spot-active')}:{})});
 const r=await replay(doc,m,prepareInput(),3000);if(m.hookError)throw m.hookError;return {r,m}};
async function spotRecoveredTests(test){
 const doc=()=>readDoc('od-standby'),recovered=(r,m)=>assert.equal(r.status==='PASS'&&m.trace.at(-1)==='SpotRecovered',true,m.trace.slice(-6).join(','));
 const notHidden=(r,m)=>{assert.equal(r.status,'FAIL',m.trace.slice(-4).join(','));assert.equal(r.error,'Runtime.Failed');assert.ok(!m.trace.includes('SpotRecovered'))};
 await test('spot-recovered: a healthy Spot keeps the EIP, OD is stopped again, and od-standby ends SUCCEEDED with no failover',async()=>{const{r,m}=await spotRecovered(doc());recovered(r,m);
  assert.ok(m.trace.includes('AbortOdMode')&&m.trace.includes('StopPreparedOd'));assert.ok(!m.trace.includes('ReacquireE2e'));assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(m.o.holder,raceSpot);
  assert.equal(m.o.odState,'stopped');assert.equal(m.o.odPublic,false);assert.ok(!m.store.has('lock#runtime'));assert.equal(m.calls.filter(x=>x.state==='Associate').length,0);assert.equal(m.store.get('promotion').holder.S,raceSpot);
  assert.equal(m.writes.filter(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop').length,1)});
 await test('spot-recovered: under a rehearsal arming (as REHEARSAL-20261129) the same abort ends SUCCEEDED and keeps the arming',async()=>{const{r,m}=await spotRecovered(doc(),{rehearsal:true});recovered(r,m);
  const md=m.store.get('mode');assert.equal(md.scope.S,'rehearsal');assert.equal(md.armedUntil.S,new Date(fixed+3*3600000).toISOString());assert.equal(m.o.holder,raceSpot);assert.equal(m.o.odState,'stopped')});
 await test('spot-recovered: a spot-active under another rehearsal arming (same approval, another armedUntil) is not this abort',async()=>{const{r,m}=await spotRecovered(doc(),{rehearsal:true,hook:m=>{const md=m.store.get('mode');md.state.S='spot-active';md.armedUntil.S=new Date(fixed+7200000).toISOString();md.updatedAt={N:String(m.now)};m.o.odState='stopped';m.o.odPublic=false}});notHidden(r,m)});
 await test('spot-recovered: an abort whose OD stop never runs is not hidden: the parent fails after its polls',async()=>{const{r,m}=await spotRecovered(doc(),{stop:false});notHidden(r,m);assert.equal(m.o.odState,'running');assert.equal(m.store.get('mode').state.S,'spot-active')});
 await test('spot-recovered: OD stopped but its public IPv4 still on is not accepted',async()=>{const{r,m}=await spotRecovered(doc(),{after:m=>{m.o.odPublic=true}});notHidden(r,m)});
 await test('spot-recovered: a promotion item naming another host is not accepted',async()=>{const{r,m}=await spotRecovered(doc(),{promotion:recoveredPromotion(vars.od_instance_id)});notHidden(r,m)});
 await test('spot-recovered: a promotion item whose target is another host is not accepted',async()=>{const p=recoveredPromotion(raceSpot);p.target.S='i-00000000000000009';const{r,m}=await spotRecovered(doc(),{promotion:p});notHidden(r,m)});
 await test('spot-recovered: a lease still held by another run keeps the parent waiting, then it fails',async()=>{const{r,m}=await spotRecovered(doc(),{after:m=>foreignLease(m,3600000)});notHidden(r,m)});
 await test('spot-recovered: a mode moved to spot-active before PromoteOd is not this abort',async()=>{const{r,m}=await spotRecovered(doc(),{hook:m=>{const md=m.store.get('mode');md.state.S='spot-active';md.updatedAt={N:String(fixed-1)};m.o.odState='stopped';m.o.odPublic=false}});notHidden(r,m);assert.ok(!m.trace.includes('RecoverySnapshot'))});
 await test('spot-recovered: a spot-active written under another approval is not this abort',async()=>{const{r,m}=await spotRecovered(doc(),{hook:m=>{const md=m.store.get('mode');md.state.S='spot-active';md.approvalRef.S='ANOTHER-APPROVAL';md.updatedAt={N:String(m.now)};m.o.odState='stopped';m.o.odPublic=false}});notHidden(r,m)});
 const bumpMode=(always)=>m=>{const prev=m.o.midHook;m.o.midHook=async(s,x)=>{if(prev)await prev(s,x);if(s==='ReadRecoveryModeAgain'&&(always||!x.bumped)){x.bumped=true;x.store.get('mode').updatedAt={N:String(x.now+1)}}}};
 await test('spot-recovered: a mode that changes between the two reads is decided only on a later poll that reads it the same twice',async()=>{const{r,m}=await spotRecovered(doc(),{after:bumpMode(false)});recovered(r,m);assert.ok(m.trace.filter(x=>x==='RecoverySnapshot').length>=2)});
 await test('spot-recovered: a mode that keeps changing is not accepted',async()=>{const{r,m}=await spotRecovered(doc(),{after:bumpMode(true)});notHidden(r,m)});
 await test('spot-recovered: a child failure (degraded) still fails the parent as before',async()=>{const m=raceFixture([readyResult()],{ReadOdPromotion:async m=>{await failingRun(m,'ReReadTarget',()=>guardPromote(m))}},{holder:'',spots:[],desired:0});const r=await replay(doc(),m,prepareInput(),3000);if(m.hookError)throw m.hookError;notHidden(r,m);assert.equal(m.store.get('mode').state.S,'degraded')});
 await test('spot-recovered: a child that never acts ends Failed after the 28 polls, with no recovery read past the mode',async()=>{const m=raceFixture([readyResult()]);const r=await replay(doc(),m,prepareInput(),3000);notHidden(r,m);assert.equal(m.calls.filter(x=>x.state==='ReadOdPromotion').length,27,'the same bound as before: $polls carries the boot poll, as the 27 real reads of REHEARSAL-20261129');assert.ok(!m.trace.includes('RecoverySnapshot'))});
 await test('spot-recovered: a real promotion goes on to the end-to-end check and never reads the recovery branch',async()=>{const m=raceFixture([readyResult()],{ReadOdPromotion:async m=>{m.o.spotState='shutting-down';assert.equal((await guardPromote(m)).status,'PASS',m.trace.join(','))}});const r=await replay(doc(),m,prepareInput(),3000);if(m.hookError)throw m.hookError;assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(m.trace.includes('ReacquireE2e'));assert.ok(!m.trace.includes('ReadRecoveryMode'));assert.equal(m.o.holder,vars.od_instance_id)});
 await test('spot-recovered: the branch reads only (no write, no lease) and every new state fails closed',async()=>{const d=doc();for(const n of ['ReadRecoveryMode','RecoverySnapshot','ReadRecoveryLease','ReadRecoveryPromotion','ReadRecoveryModeAgain']){const st=d.States[n];assert.ok(/:(getItem|describe[A-Za-z]+)$/.test(st.Resource),n);assert.ok(st.Catch.every(c=>['Failure','Failed'].includes(c.Next)),n)}
  for(const n of ['RecoveryModeChoice','SpotRecoveredChoice'])assert.equal(d.States[n].Default,'Failed',n);assert.equal(d.States.SpotRecovered.Type,'Succeed');assert.equal(d.States.ReleasePromoteOd.Next,'WaitOdPromotion')});
}

// P3-a4. A prepare that ended without Failure, and a close another workflow must not overwrite. Real windows come from the Terraform source.
const workflowWindow=name=>Number(fs.readFileSync(path.join(here,'../runtime_orchestration.tf'),'utf8').match(new RegExp('definition\\s+= "'+name+'\\.asl\\.json"\\s+timeout_seconds = (\\d+)'))[1]);
export const QUIESCE=4800000;
export const orphanFixture=(ago=QUIESCE,extra={},day={})=>{const m=raceFixture([readyResult()],{},{odState:'running',odPublic:true,holder:'',spots:[],desired:0,...extra});m.store.get('mode').state.S='failover-prep';m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(m.now-ago)},odDeadline:{N:String(m.now+7200000)},starts:{N:'1'},...day});return m};
// Production. A prepare that started the OD ago ms before and still owns it, with the address parked on it and an OD proof made at readyAt.
export const bootingOd=({state='failover-prep',ago=120000,readyAt=fixed-86400000,odState='running'}={})=>{const md=fixture().store.get('mode');md.state.S=state;md.scope.S='production';delete md.armedUntil;return fixture({mode:md,holder:OD,odState,odPublic:true,ready:{[OD]:{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(readyAt)},validUntil:{N:String(readyAt+600000)}}},day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-ago)},starts:{N:'1'}}})};
export const odRunningEvent=()=>({trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-od-running',source:'aws.ec2','detail-type':'EC2 Instance State-change Notification',detail:{'instance-id':OD,state:'running'}}});
export const proofRequested=m=>m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='observed-holder-proof-expired');
// The origin-guard child of an od-standby failback: OD still running with its public IPv4 off, an attested Spot as target, and
// the day item of a parent whose window ends at until.
export const failbackChild=({until=fixed+1800000}={})=>{const md=fixture().store.get('mode');md.state.S='failback';md.scope.S='production';delete md.armedUntil;return fixture({mode:md,holder:OD,odState:'running',odPublic:false,spots:[SPOT],desired:1,ready:{[SPOT]:{pk:{S:'ready#'+SPOT},instanceId:{S:SPOT},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(fixed-1000)},validUntil:{N:String(fixed+600000)}}},day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'1'},failbackUntil:{N:String(until)}}})};
// A live od-standby failback parent with one origin-guard tick run at the parent's state tickAt: ReadFailbackAddress is between
// the child's release and the parent's re-acquire, FailbackE2eRead inside the parent's end-to-end smoke.
export const failbackParent=(tickAt,guard=readDoc('origin-guard'))=>{let ran=false;const out={tick:null};const md=fixture().store.get('mode');md.state.S='od-active';md.scope.S='production';delete md.armedUntil;
 out.m=fixture({mode:md,odState:'running',odPublic:true,holder:OD,spots:[SPOT],desired:1,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'0'}},instanceRecord:{pk:{S:'instance#'+SPOT},firstInServiceAt:{N:String(fixed-900001)}},
  midHook:async(state,m)=>{if(state!==tickAt||ran)return;ran=true;const n=m.writes.length,from=m.trace.length;const r=await replay(guard,m,{trigger:'manual',scheduledTime:'manual-tick-'+tickAt,intent:'reconcile'},1500,'guard-tick');out.tick={status:r.status,last:m.trace.slice(from).at(-1),writes:m.writes.length-n,stop:odStopRequested(m,n),od:m.o.odState}}});
 return out};
export const failbackParentInput=()=>({trigger:'manual',scheduledTime:'manual-failback',action:'supervise'});
export const failbackInput=()=>({trigger:'manual',scheduledTime:'manual-failback-RequestFailback',intent:'failback',target:SPOT});
export const odStopRequested=(m,from=0)=>m.writes.slice(from).some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop');
export const reconcile=(m,key='recovery-tick')=>({trigger:'manual',scheduledTime:key,intent:'reconcile'});
export const awsWrites=(m,from=0)=>m.writes.slice(from).filter(x=>!x.operation.startsWith('ddb:')).map(x=>x.operation);
// od-standby fails while day-close waits for the lease, cooperatively on one store, then day-close finishes.
export async function crossedClose(standby=readDoc('od-standby'),close=readDoc('day-close')){let started=false,releaseAtBootstrap,finished,closing;const reached=new Promise(r=>{releaseAtBootstrap=r}),done=new Promise(r=>{finished=r});
 const m=raceFixture([notReady(),readyResult()],{},{holder:'',childNoChange:false,midHook:async(state,m)=>{if(state==='OdReadinessRead'&&!started){started=true;closing=replay(close,m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString(),rdsStop:'schedule',parkEip:'od'},3000,'close');await reached}else if(state==='Bootstrap'&&started&&!m.closeWaited){m.closeWaited=true;m.modeWhenClosing=m.store.get('mode').state.S;releaseAtBootstrap();await done;m.modeAfterStandby=m.store.get('mode').state.S;m.leaseAfterStandby=m.store.has('lock#runtime')}else if(state==='ReadNightRds')m.o.dbStatus='stopping'}});
 const standbyResult=await replay(standby,m,prepareInput(),3000);finished();const closeResult=await closing;return {m,standbyResult,closeResult}}
async function recoveryTests(test){
 const od=vars.od_instance_id,dayKey='day#2026-10-21',guard=(m,key)=>guardRun(m,reconcile(m,key));
 const lease=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop();const starts=m=>m.store.get(dayKey)?.starts?.N;
 const asked=(m,from=0)=>m.writes.slice(from).filter(x=>x.operation==='startExecution').map(x=>JSON.parse(x.args.Input).action);
 const state=(m,mode,eip,odState,owner,count,aws=0)=>{assert.equal(m.store.get('mode').state.S,mode,'mode');assert.equal(m.o.holder,eip,'eip');assert.equal(m.o.odState,odState,'od');assert.equal(lease(m),owner,'lease');assert.equal(starts(m),count,'starts');assert.equal(awsWrites(m).length,aws,'aws writes '+awsWrites(m))};
 const pendingBoot=(m)=>{const c=m.call;m.call=async(res,a,s)=>{const x=await c(res,a,s);if(s==='PollBoot')x.Reservations[0].Instances[0].State.Name='pending';return x}};
 const neverOnline=(m)=>{const c=m.call;m.call=async(res,a,s)=>{if(s==='ReadSsmOnline'){m.calls.push({state:s});return {InstanceInformationList:[]}}return c(res,a,s)}};
 const prepare=(m)=>replay(readDoc('od-standby'),m,prepareInput(),3000);
 const starter=()=>raceFixture([readyResult()],{},{holder:'',spots:[],desired:0});
 const startWrites=['modifyNetworkInterfaceAttribute','putParameter','startInstances'];
 await test('P3-a4: BootChoice out of polls cleans up, with no host or EIP write',async()=>{const m=starter();pendingBoot(m);const r=await prepare(m);assert.equal(r.error,'Runtime.Failed');assert.ok(m.trace.includes('MarkDegraded'));assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(lease(m),undefined);assert.equal(starts(m),'1');assert.equal(m.o.holder,'');assert.equal(awsWrites(m).filter(x=>x==='stopInstances'||x==='associateAddress').length,0);assert.equal(awsWrites(m).filter(x=>x==='startInstances').length,1)});
 await test('P3-a4: SsmOnlineChoice out of attempts cleans up, then the next tick asks to stop only',async()=>{const m=starter();neverOnline(m);const r=await prepare(m);assert.equal(r.error,'Runtime.Failed');assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(lease(m),undefined);assert.equal(starts(m),'1');assert.equal(m.o.odState,'running');assert.equal(awsWrites(m).filter(x=>x==='stopInstances').length,0);const before=m.writes.length;m.now+=60000;await guard(m,'after-online');assert.deepEqual(asked(m,before),['stop']);assert.equal(m.writes.slice(before).filter(x=>x.operation==='startInstances').length,0)});
 await test('P3-a4: both cleanups fail closed when disarmed or under maintenance',async()=>{for(const setup of [pendingBoot,neverOnline])for(const change of [m=>{m.store.get('mode').enabled.BOOL=false},m=>{m.store.set('maintenance',{pk:{S:'maintenance'}})}]){const m=starter();setup(m);m.o.midHook=async(s,m)=>{if(s==='PollBoot'&&!m.changed){m.changed=true;change(m)}};const r=await prepare(m);assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'failover-prep');assert.ok(m.trace.includes('ReacquireFailure'));assert.ok(!m.trace.includes('MarkDegraded'));assert.equal(awsWrites(m).filter(x=>x==='stopInstances'||x==='associateAddress').length,0)}});
 await test('P3-a4: a lease busy past the retry stays orphaned, then clears only after the lease and the quiet time',async()=>{const m=raceFixture([readyResult()],{ReadSsmOnline:async m=>foreignLease(m,3600000)},{holder:'',spots:[],desired:0});await prepare(m);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(lease(m),'guard');m.now=Number(m.store.get('lock#runtime').expiresAt.N)+1;m.now=Math.max(m.now,Number(m.store.get(dayKey).odStartedAt.N)+QUIESCE);const r=await guard(m,'after-busy');assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(lease(m),undefined)});
 await test('P3-a4: a tick during a normal boot wait does nothing',async()=>{let writes,status;const m=raceFixture([notReady(),readyResult()],{PollBoot:async m=>{const before=m.writes.length,now=m.now;status=(await guard(m,'during-boot')).status;writes=m.writes.length-before;m.now=now},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});const r=await prepare(m);if(m.hookError)throw m.hookError;assert.equal(status,'PASS');assert.equal(writes,0);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,od)});
 await test('P3-a4: during a NOT_READY wait no attempt clears anything, even with the clock past the quiet time',async()=>{const seen={};const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now,before=m.writes.length;m.store.get(dayKey).odStartedAt.N=String(m.now-QUIESCE);const r=await guard(m,'during-wait');seen.status=r.error;seen.writes=m.writes.length-before;seen.mode=m.store.get('mode').state.S;seen.lease=lease(m);seen.at=m.trace.at(-2);m.now=now}},{holder:''});await prepare(m);if(m.hookError)throw m.hookError;assert.equal(seen.status,'Runtime.Failed');assert.equal(seen.at,'BootstrapBusy');assert.equal(seen.writes,0);assert.equal(seen.mode,'failover-prep');assert.equal(seen.lease,'test')});
 await test('P3-a4: one second before the quiet time ends nothing is cleared',async()=>{const m=orphanFixture(QUIESCE-1000);const r=await guard(m);assert.equal(r.status,'PASS');assert.ok(!m.trace.includes('BootstrapOrphan'));state(m,'failover-prep','','running',undefined,'1');assert.equal(m.writes.length,0)});
 await test('P3-a4: the quiet time covers both write windows from the Terraform source',async()=>{assert.ok(QUIESCE>=(workflowWindow('od-standby')+workflowWindow('origin-guard'))*1000);assert.ok(JSON.stringify(readDoc('origin-guard').States.Reconcile.Choices[0]).includes('+'+QUIESCE))});
 await test('P3-a4: past its window a run cannot write, whatever its status',async()=>{const real={write_window_ms:workflowWindow('od-standby')*1000,lease_ms:(workflowWindow('od-standby')+600)*1000,write_margin_ms:120000};const m=raceFixture([readyResult()],{ReadSsmOnline:async m=>{m.now+=workflowWindow('od-standby')*1000}},{holder:'',spots:[],desired:0});const r=await replay(readDoc('od-standby',real),m,prepareInput(),3000);assert.equal(r.status,'FAIL');assert.equal(sent(m),0);assert.ok(!m.store.has('ready#'+od));assert.equal(m.writes.filter(x=>x.operation==='startExecution').length,0)});
 await test('P3-a4: timed out with its lease still valid is left alone',async()=>{const m=orphanFixture(QUIESCE,{lock:{pk:{S:'lock#runtime'},owner:{S:'arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:dead'},lockToken:{S:'dead'},expiresAt:{N:String(fixed+600000)},writeUntil:{N:String(fixed-1)},redriveCount:{N:'0'}}});const r=await guard(m);assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.at(-2),'BootstrapBusy');state(m,'failover-prep','','running','dead','1')});
 await test('P3-a4: timed out with its lease expired moves to degraded and records it, with no AWS write',async()=>{const m=orphanFixture(QUIESCE,{lock:{pk:{S:'lock#runtime'},owner:{S:'arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:dead'},lockToken:{S:'dead'},expiresAt:{N:String(fixed-1)},writeUntil:{N:String(fixed-1)},redriveCount:{N:'0'}}});const r=await guard(m);assert.equal(r.status,'PASS',m.trace.join(','));state(m,'degraded','','running',undefined,'1');assert.ok(Number(m.store.get(dayKey).orphanClearedAt.N)>=fixed);assert.ok(!m.trace.includes('Associate'))});
 await test('P3-a4: another run holding the lease is never taken over',async()=>{const m=orphanFixture();foreignLease(m,3600000);const before=structuredClone(m.store.get('lock#runtime'));const r=await guard(m);assert.equal(r.error,'Runtime.Failed');assert.deepEqual(m.store.get('lock#runtime'),before);state(m,'failover-prep','','running','guard','1')});
 for(const[label,set,clear]of[['maintenance',m=>m.store.set('maintenance',{pk:{S:'maintenance'}}),m=>m.store.delete('maintenance')],['arming off',m=>{m.store.get('mode').enabled.BOOL=false},m=>{m.store.get('mode').enabled.BOOL=true}]])
  await test('P3-a4: '+label+' stops the cleanup, and clearing it allows it',async()=>{const m=orphanFixture();set(m);const r=await guard(m);assert.equal(r.error,'NotArmed');state(m,'failover-prep','','running',undefined,'1');assert.equal(m.writes.length,0);clear(m);assert.equal((await guard(m,'after-clear')).status,'PASS');state(m,'degraded','','running',undefined,'1')});
 await test('P3-a4: OD running with the EIP on Spot goes degraded, then only stopping OD is asked',async()=>{const m=orphanFixture(QUIESCE,{holder:raceSpot,spots:[raceSpot],desired:1});assert.equal((await guard(m)).status,'PASS',m.trace.join(','));state(m,'degraded',raceSpot,'running',undefined,'1');const before=m.writes.length;m.now+=60000;await guard(m,'next');assert.equal(m.calls.filter(x=>x.state==='Associate').length,0);assert.equal(m.o.holder,raceSpot);assert.deepEqual(awsWrites(m,before).filter(x=>x!=='startExecution'),[])});
 await test('P3-a4: OD running with the EIP on OD is never cleared or stopped: it asks for a fresh proof',async()=>{const m=orphanFixture(QUIESCE,{holder:od});const r=await guard(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(!m.trace.includes('BootstrapOrphan'));assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(m.o.holder,od);assert.equal(m.o.odState,'running');assert.ok(!m.writes.some(x=>x.operation==='stopInstances'));assert.deepEqual(asked(m),['supervise'])});
 await test('P3-a4: EIP on OD past its deadline is still not cleared by this rule',async()=>{const m=orphanFixture(QUIESCE,{holder:od},{odDeadline:{N:String(fixed-1)}});await guard(m);assert.ok(!m.trace.includes('BootstrapOrphan'));assert.equal(m.store.get('mode').state.S,'failover-prep');assert.ok(!m.writes.some(x=>x.operation==='stopInstances'))});
 await test('P3-a4: OD stopped with the EIP on Spot goes degraded and starts nothing',async()=>{const m=orphanFixture(QUIESCE,{holder:raceSpot,spots:[raceSpot],desired:1,odState:'stopped',odPublic:false});assert.equal((await guard(m)).status,'PASS',m.trace.join(','));state(m,'degraded',raceSpot,'stopped',undefined,'1')});
 await test('P3-a4: with no holder and OD stopped the next tick asks to prepare, counted once',async()=>{const m=orphanFixture(QUIESCE,{odState:'stopped',odPublic:false});await guard(m);assert.equal(m.store.get('mode').state.S,'degraded');const before=m.writes.length;await guard(m,'next');assert.deepEqual(asked(m,before),['prepare']);assert.equal(starts(m),'1')});
 await test('P3-a4: a failing Spot and an OD still recovering are not treated as orphaned',async()=>{const m=raceFixture([notReady(),notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now,before=m.writes.length;m.o.spotState='shutting-down';m.o.holder='';m.o.spots=[];const r=await guard(m,'spot-gone');if(r.status!=='PASS'||m.writes.length!==before||m.trace.includes('BootstrapOrphan'))throw Error('cleared a live prepare');m.now=now},ReadOdPromotion:async m=>{await guardPromote(m)}});const r=await prepare(m);if(m.hookError)throw m.hookError;assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,od);assert.equal(starts(m),'1')});
 await test('P3-a4: the holder or the day changing before the transaction releases with no write',async()=>{for(const change of [m=>{m.o.holder=od},m=>{m.store.get(dayKey).odStartedAt.N=String(m.now)},m=>{m.store.delete(dayKey)}]){const m=orphanFixture(QUIESCE,{midHook:async(s,m)=>{if(s==='OrphanSnapshot'&&!m.changed){m.changed=true;change(m)}}});const r=await guard(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(m.trace.includes('BootstrapOrphan'));assert.ok(!m.trace.includes('OrphanDegraded'));assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(lease(m),undefined)}});
 await test('P3-a4: a change between the re-read and the transaction is refused by it',async()=>{const m=orphanFixture(QUIESCE,{midHook:async(s,m)=>{if(s==='OrphanDegraded'&&!m.changed){m.changed=true;m.store.get(dayKey).odStartedAt.N=String(m.now)}}});await guard(m);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(m.store.get(dayKey).orphanClearedAt,undefined);assert.equal(lease(m),undefined)});
 await test('P3-a4: a read error while cleaning releases with no write',async()=>{const m=orphanFixture(QUIESCE,{failAt:'OrphanReadDay'});const r=await guard(m);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(lease(m),undefined);assert.equal(r.status,'PASS')});
 await test('P3-a4: no recorded start fails with a manual-recovery error and no write',async()=>{const m=orphanFixture(QUIESCE);m.store.delete(dayKey);const r=await guard(m);assert.equal(r.error,'Runtime.ManualRecovery');assert.equal(m.writes.length,0);assert.equal(m.store.get('mode').state.S,'failover-prep')});
 await test('P3-a4: the same run key twice writes once',async()=>{const m=orphanFixture();assert.equal((await guard(m,'same-key')).status,'PASS');m.store.get('mode').state.S='failover-prep';const before=m.writes.length,cleared=m.store.get(dayKey).orphanClearedAt;const r=await guard(m,'same-key');assert.equal(r.status,'FAIL');assert.equal(m.writes.length,before);assert.deepEqual(m.store.get(dayKey).orphanClearedAt,cleared)});
 await test('P3-a4: an event replay reaches the same decision and the same key is refused',async()=>{const event=m=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-ecs-dup',source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}}});const m=orphanFixture();assert.equal((await guardRun(m,event(m))).status,'PASS',m.trace.slice(-4).join(','));assert.equal(m.store.get('mode').state.S,'degraded');m.store.get('mode').state.S='failover-prep';const before=m.writes.length;assert.equal((await guardRun(m,event(m))).status,'FAIL');assert.equal(m.writes.length,before)});
 for(const[label,bad]of[['the wrong SHA',a=>{a.sha.S='b'.repeat(40)}],['another instance',a=>{a.instanceId.S='i-00000000000000009'}],['expired',a=>{a.validUntil.N=String(fixed-1)}],['another task definition',a=>{a.taskDefinition.S=TD+'9'}]])
  await test('P3-a4: a Ready Attestation with '+label+' is not reused to recover',async()=>{const m=orphanFixture(QUIESCE,{holder:raceSpot,spots:[raceSpot],desired:1});bad(m.store.get('ready#'+raceSpot));await guard(m);assert.equal(m.store.get('mode').state.S,'degraded');const before=m.calls.length;const r=await guard(m,'next');assert.equal(r.status,'FAIL',m.trace.slice(-3).join(','));assert.equal(m.trace.at(-2),'PromotionPolicy');assert.equal(m.calls.slice(before).filter(x=>x.state==='Associate').length,0);assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(m.o.holder,raceSpot)});
 await test('P3-a4: a good attestation on a healthy Spot still recovers through the existing promotion',async()=>{const m=orphanFixture(QUIESCE,{holder:raceSpot,spots:[raceSpot],desired:1});await guard(m);const r=await guard(m,'next');assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(m.o.holder,raceSpot);assert.deepEqual(asked(m),['stop'])});
 await test('P3-a4: the daily start limit still holds through repeated failures',async()=>{const m=starter();pendingBoot(m);const rows=[];for(let i=1;i<=4;i++){const b=m.writes.length,r=await replay(readDoc('od-standby'),m,guardPrepareAt('cycle-'+i),3000,'cycle-'+i);rows.push([r.status,m.writes.slice(b).filter(x=>x.operation==='startInstances').length,starts(m)]);m.o.odState='stopped';m.now+=60000}assert.deepEqual(rows,[['FAIL',1,'1'],['FAIL',1,'2'],['FAIL',1,'3'],['FAIL',0,'3']]);const before=m.writes.length;await guard(m,'after-limit');assert.deepEqual(asked(m,before),['prepare']);const b2=m.writes.length,r=await replay(readDoc('od-standby'),m,guardPrepareAt('cycle-5'),3000,'cycle-5');assert.equal(r.status,'FAIL');assert.equal(m.writes.length,b2)});
 await test('P3-a4: od-standby failing during day-close leaves it to finish',async()=>{const {m,standbyResult,closeResult}=await crossedClose();assert.equal(standbyResult.status,'FAIL');assert.equal(m.modeWhenClosing,'day-close');assert.equal(m.modeAfterStandby,'day-close');assert.equal(m.leaseAfterStandby,false);assert.equal(closeResult.status,'PASS',m.trace.slice(-6).join(','));assert.equal(m.store.get('mode').state.S,'off');assert.equal(m.o.odState,'stopped');assert.equal(m.o.holder,od);assert.equal(m.o.desired,0);assert.equal(lease(m),undefined);assert.equal(starts(m),'1');assert.equal(sent(m),1)});
 await test('P3-a4: origin-guard failing during day-close leaves it alone, and only parking may degrade it',async()=>{const m=orphanFixture(0,{holder:raceSpot,spots:[raceSpot],desired:1});m.store.get('mode').state.S='day-close';m.o.failAt='StopStray';const r=await guard(m);assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'day-close');assert.equal(lease(m),undefined);const p=orphanFixture(0,{holder:raceSpot,spots:[],desired:0,odState:'stopped',odPublic:false,failAt:'Associate',error:'Ec2.UnauthorizedOperation'});p.store.get('mode').state.S='day-close';p.o.holder='';const q=await guardRun(p,{trigger:'manual',scheduledTime:'park',intent:'park-od'});assert.equal(q.status,'FAIL');assert.equal(p.store.get('mode').state.S,'degraded')});
 await test('P3-a4: a late change to day-close is refused by the transaction too',async()=>{for(const[name,run]of[['od-standby',m=>replay(readDoc('od-standby'),m,prepareInput(),3000)]]){const m=starter();m.o.failAt='SetDesiredSha';m.o.midHook=async(s,m)=>{if(s==='MarkDegraded')m.store.get('mode').state.S='day-close'};await run(m);assert.equal(m.store.get('mode').state.S,'day-close',name);assert.equal(lease(m),undefined,name)}});
 await test('P3-a4: day-close failing by itself still ends degraded',async()=>{const m=orphanFixture(0,{holder:raceSpot,spots:[raceSpot],desired:1,dbStatus:'available',failAt:'ScaleZero'});m.store.get('mode').state.S='spot-active';const r=await replay(readDoc('day-close'),m,{trigger:'manual',scheduledTime:'close-own',rdsStop:'schedule',parkEip:'od'},3000,'close');assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded')});
 await test('P3-a4: only origin-guard has the cleanup, and it writes nothing but the mode and the day',async()=>{for(const name of names)assert.equal('OrphanDegraded' in readDoc(name).States,name==='origin-guard');const d=readDoc('origin-guard').States;const orphan=Object.entries(d).filter(([n])=>n.startsWith('Orphan'));assert.ok(orphan.every(([n,s])=>s.Type!=='Task'||/:(getItem|describe[A-Za-z]*|transactWriteItems)$/.test(s.Resource)));const items=d.OrphanDegraded.Arguments.TransactItems.flatMap(x=>Object.entries(x)).filter(([k])=>k!=='ConditionCheck').map(([k,v])=>k+':'+v.Key.pk.S.replace(/\{%.*%\}/,'day'));assert.deepEqual(items.sort(),['Update:day','Update:lock#runtime','Update:mode'])});
}

// Only the run that owns a transition may mark it degraded. Nested runs fail transiently on their own state while a prepare is under way.
export const failingRun=async(m,state,run)=>{const now=m.now,failAt=m.o.failAt,error=m.o.error;m.o.failAt=state;m.o.error='States.TaskFailed';const r=await run();m.o.failAt=failAt;m.o.error=error;const seen={status:r.status,error:r.error,mode:m.store.get('mode').state.S,lease:m.store.get('lock#runtime')?.owner?.S?.split(':').pop()};m.now=now;return seen};
// Two prepares both past the gate: the first takes the lease and the mode, the second gets the lease during the boot wait.
export async function racingPrepares(first=readDoc('od-standby'),second=readDoc('od-standby')){let release,arrived,running;const released=new Promise(r=>{release=r}),atBootstrap=new Promise(r=>{arrived=r});
 const m=raceFixture([readyResult()],{},{holder:raceSpot,midHook:async(state,m)=>{if(state==='FailoverMode'&&!running){running=replay(second,m,guardPrepareAt('second-prepare'),3000,'second');await atBootstrap}else if(state==='Bootstrap'&&running&&!m.waited){m.waited=true;arrived();await released}else if(state==='PollBoot'&&!m.released){m.released=true;release();m.second=await running;m.afterSecond=m.store.get('mode').state.S;m.leaseAfterSecond=m.store.has('lock#runtime')}else if(state==='ReadOdPromotion'&&!m.promoted){m.promoted=true;m.o.spotState='shutting-down';await guardPromote(m)}}});
 const firstResult=await replay(first,m,prepareInput(),3000,'first');return {m,firstResult,secondResult:m.second}}
async function ownershipTests(test){
 const od=vars.od_instance_id,dayKey='day#2026-10-21',tick=(m,k)=>guardRun(m,reconcile(m,k),k);
 const promoted=m=>{assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,od);assert.equal(m.store.get(dayKey).starts.N,'1');assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1);assert.equal(m.calls.filter(x=>x.state==='Associate').length,1);assert.equal(m.store.has('lock#runtime'),false)};
 const live=(hooks,script=[readyResult()])=>raceFixture(script,{...hooks,ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});
 const finish=async m=>{const r=await replay(readDoc('od-standby'),m,prepareInput(),3000);if(m.hookError)throw m.hookError;assert.equal(r.status,'PASS',m.trace.slice(-8).join(','));promoted(m)};
 const event=(m,source,type,detail)=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-'+source+'-'+type.length,source,'detail-type':type,detail}});
 const launch=m=>event(m,'aws.autoscaling','EC2 Instance Launch Successful',{AutoScalingGroupName:vars.asg_name,EC2InstanceId:'i-00000000000000003'});
 const ecs=m=>event(m,'aws.ecs','ECS Task State Change',{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'});
 for(const state of ['ReadInstances','ReadAddress','ReadRds','ReadTickReady','ReadTickDay'])
  await test('ownership: a tick failing on '+state+' during the boot wait leaves the prepare running',async()=>{let seen;const m=live({PollBoot:async m=>{seen=await failingRun(m,state,()=>tick(m,'failing-tick'))}});await finish(m);assert.equal(seen.status,'FAIL');assert.equal(seen.mode,'failover-prep');assert.equal(seen.lease,undefined)});
 await test('ownership: a launch event failing after taking the lease releases it and the prepare continues',async()=>{let seen;const m=live({PollBoot:async m=>{seen=await failingRun(m,'ReadLaunchDay',()=>guardRun(m,launch(m),'launch'))}});await finish(m);assert.equal(seen.status,'FAIL');assert.equal(seen.mode,'failover-prep');assert.equal(seen.lease,undefined)});
 await test('ownership: an event-started od-standby failing during the boot wait leaves the prepare running',async()=>{let seen;const m=live({PollBoot:async m=>{seen=await failingRun(m,'ReadHold',()=>replay(readDoc('od-standby'),m,ecs(m),1500,'event'))}});await finish(m);assert.equal(seen.status,'FAIL');assert.equal(seen.mode,'failover-prep');assert.equal(seen.lease,undefined)});
 await test('ownership: a supervise child failing during the boot wait leaves the prepare running',async()=>{let seen;const m=live({PollBoot:async m=>{seen=await failingRun(m,'ReadDay',()=>replay(readDoc('od-standby'),m,{trigger:'manual',scheduledTime:'manual-supervise',action:'supervise',reason:'guard-health'},1500,'child'))}});await finish(m);assert.equal(seen.mode,'failover-prep')});
 await test('ownership: a day-open failing while OD is prepared leaves it running',async()=>{let seen;const m=live({PollBoot:async m=>{seen=await failingRun(m,'ReadInstances',()=>replay(readDoc('day-open'),m,{trigger:'manual',scheduledTime:'manual-open'},1500,'open'))}});await finish(m);assert.equal(seen.mode,'failover-prep')});
 await test('ownership: during the NOT_READY wait a failing guard changes nothing',async()=>{let seen;const m=live({OdReadinessRead:async m=>{seen=await failingRun(m,'ReadTickDay',()=>tick(m,'wait-tick'))}},[notReady(),readyResult()]);await finish(m);assert.equal(seen.mode,'failover-prep');assert.equal(seen.lease,'test');assert.equal(sent(m),2)});
 await test('ownership: two prepares past the gate keep one boot, one start and one recovery; the second ends prepare-owned-by-peer after releasing its lease',async()=>{const {m,firstResult,secondResult}=await racingPrepares();assert.equal(secondResult.status,'PASS');assert.ok(m.trace.includes('ReleasePeerPrepare')&&m.trace.includes('PrepareOwnedByPeer'),'second took the peer path');assert.equal(m.afterSecond,'failover-prep');assert.equal(m.leaseAfterSecond,false);assert.equal(firstResult.status,'PASS',m.trace.slice(-8).join(','));promoted(m)});
 await test('ownership: the owner still cleans up after its own failure',async()=>{const m=raceFixture([readyResult()],{},{holder:'',spots:[],desired:0,failAt:'SetDesiredSha'});const r=await replay(readDoc('od-standby'),m,prepareInput(),3000);assert.equal(r.error,'Runtime.Failed');assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(m.store.has('lock#runtime'),false)});
 await test('ownership: a promotion that fails still marks degraded and the next tick can recover',async()=>{const m=raceFixture([readyResult()],{ReadOdPromotion:async m=>{await failingRun(m,'ReReadTarget',()=>guardPromote(m))}},{holder:'',spots:[],desired:0});const r=await replay(readDoc('od-standby'),m,prepareInput(),3000);if(m.hookError)throw m.hookError;assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(m.calls.filter(x=>x.state==='Associate').length,0);const before=m.writes.length;m.now+=60000;await tick(m,'after-promote');assert.ok(m.writes.slice(before).some(x=>x.operation==='startExecution'))});
 await test('ownership: a failed failback still marks degraded',async()=>{const m=raceFixture([readyResult()],{},{holder:od,odState:'running',odPublic:true,spots:[raceSpot],desired:1,day:{pk:{S:dayKey},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'0'}},failAt:'DisableOdPublic',error:'Ec2.UnauthorizedOperation',instanceRecord:{pk:{S:'instance#'+raceSpot},firstInServiceAt:{N:String(fixed-900001)}}});m.store.get('mode').state.S='od-active';const r=await replay(readDoc('od-standby'),m,{trigger:'manual',scheduledTime:'manual-failback',action:'supervise'},3000);assert.equal(r.status,'FAIL',m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'degraded')});
 await test('ownership: no lease-holding read ends a run in Failed',async()=>{for(const name of ['day-open','origin-guard','od-standby'])for(const[n,st]of Object.entries(readDoc(name).States)){if(st.Type!=='Task'||!/:(get|describe)[A-Za-z]*$/.test(st.Resource)||['ReadMode','ReadMaintenance','ReadBusyLease','ReadFailureMode','ReadFailureLease'].includes(n)||/^Reacquire[A-Za-z0-9]+(LeaseRead|ModeRead|MaintenanceRead)$/.test(n))continue;for(const c of st.Catch)assert.notEqual(c.Next,'Failed',name+'/'+n)}});
 await test('quiet time: only a prepare can return to failover-prep after waiting without the lease',async()=>{const found=[];for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States)){if(!st.Resource?.endsWith(':transactWriteItems'))continue;const tx=st.Arguments.TransactItems;if(!tx.some(x=>x.Put?.Item.pk.S==='lock#runtime'))continue;const mode=tx.map(x=>x.ConditionCheck).find(x=>x?.Key?.pk?.S==='mode');const values=Object.entries(mode.ExpressionAttributeValues).filter(([k])=>/^:s\d+$/.test(k)).map(([,v])=>v.S);if(n!=='Bootstrap'&&n!=='ReacquireFailure'&&values.includes('failover-prep'))found.push(name+'/'+n)}assert.deepEqual(found.sort(),['od-standby/ReacquireA1','od-standby/ReacquireEarly','od-standby/ReacquireReadiness'])});
 await test('quiet time: the path from each of those re-acquires starts at a prepare that wrote odStartedAt',async()=>{const d=readDoc('od-standby').States,seen=new Set(),queue=['RecordStart'];while(queue.length){const n=queue.pop();if(seen.has(n)||!d[n])continue;seen.add(n);const s=d[n];queue.push(s.Next,s.Default,...(s.Choices??[]).map(c=>c.Next),...(s.Catch??[]).map(c=>c.Next))}for(const n of ['ReacquireReadiness','ReacquireEarly','ReacquireA1'])assert.ok(seen.has(n),n);const before=new Set();const back=(target)=>{for(const[n,s]of Object.entries(d))if([s.Next,s.Default,...(s.Choices??[]).map(c=>c.Next),...(s.Catch??[]).map(c=>c.Next)].includes(target)&&!before.has(n)){before.add(n);if(n!=='RecordStart'&&n!=='FenceStartOd')back(n)}};back('ReacquireReadiness');assert.ok(!before.has('PathChoice'))});
 await test('ticks: the schedule is every 30 minutes, 08:00 to 21:30 JST, weekdays',async()=>{const tf=fs.readFileSync(path.join(here,'../runtime_orchestration.tf'),'utf8');assert.match(tf,/origin_guard_tick = \{[\s\S]*?schedule_expression = "cron\(0\/30 8-21 \? \* MON-FRI \*\)"/);assert.match(tf,/schedule_expression_timezone = "Asia\/Tokyo"/)});
 await test('ticks: a prepare too late for the quiet time is closed by day-close from failover-prep',async()=>{const m=orphanFixture(60000,{childNoChange:false,dbStatus:'stopping'});const r=await replay(readDoc('day-close'),m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString(),rdsStop:'schedule',parkEip:'od'},3000,'close');assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));assert.equal(m.store.get('mode').state.S,'off');assert.equal(m.o.odState,'stopped');assert.equal(m.o.holder,od)});
}

// P3-a5. A close owns the mode only once its CloseMode committed, and every stop after that releases its own lease.
export const closeFixture=(extra={})=>{const md=fixture().store.get('mode');md.state.S='spot-active';md.scope.S='production';delete md.armedUntil;return fixture({mode:md,odState:'running',odPublic:true,desired:1,spots:[raceSpot],holder:raceSpot,...extra})};
export const closeInput=(m,key)=>({trigger:'scheduler',scheduledTime:key??new Date(m.now).toISOString(),rdsStop:'schedule',parkEip:'od'});
export const runClose=(m,name='close',key,doc=readDoc('day-close'))=>replay(doc,m,closeInput(m,key),3000,name);
export const closing=(m,extra)=>{const before=m.o.midHook;m.o.midHook=async(state,x)=>{if(before)await before(state,x);if(state==='ReadNightRds')x.o.dbStatus='stopping';if(extra)await extra(state,x)};return m};
export const lostResponse=(m,state='CloseMode')=>{const c=m.call;m.call=async(res,a,s)=>{const x=await c(res,a,s);if(s===state&&!m.lost){m.lost=true;throw Object.assign(Error('response lost'),{awsError:'States.TaskFailed'})}return x};return m};
async function dayCloseTests(test){
 const od=vars.od_instance_id,lease=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop(),mode=m=>m.store.get('mode').state.S,dayKey='day#2026-10-21';
 const off=(m)=>{assert.equal(mode(m),'off');assert.equal(m.o.desired,0);assert.equal(m.o.odState,'stopped');assert.equal(m.o.odPublic,false);assert.equal(m.o.holder,od);assert.ok(['stopping','stopped'].includes(m.o.dbStatus));assert.equal(lease(m),undefined)};
 const failedClose=(r,m)=>{assert.equal(r.status,'FAIL');assert.equal(r.error,'Runtime.Failed');assert.equal(mode(m),'degraded');assert.equal(lease(m),undefined);assert.notEqual(m.trace.at(-1),'Done')};
 const live=(hooks)=>raceFixture([notReady(),readyResult()],{...hooks,ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});
 const finishPrepare=async m=>{const r=await replay(readDoc('od-standby'),m,prepareInput(),3000);if(m.hookError)throw m.hookError;assert.equal(r.status,'PASS',m.trace.slice(-8).join(','));assert.equal(mode(m),'od-active');assert.equal(m.o.holder,od);assert.equal(m.store.get(dayKey).starts.N,'1');assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1)};
 await test('day-close: the normal path still scales to 0, stops OD, parks the EIP, leaves RDS stopping and ends off',async()=>{const m=closing(closeFixture({childNoChange:false}));const r=await runClose(m);assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));off(m);const w=awsWrites(m);assert.ok(w.indexOf('setDesiredCapacity')<w.indexOf('stopInstances'));assert.ok(w.indexOf('stopInstances')<w.indexOf('startExecution'));assert.ok(!w.includes('startInstances'))});
 for(const[label,hook]of[['the boot wait','PollBoot'],['a NOT_READY wait','OdReadinessRead']])for(const state of ['ReadInstances','ReadAddress','ReadRds','ReadTaskDefinition'])
  await test('day-close: a read error on '+state+' before CloseMode during '+label+' leaves the prepare running',async()=>{let seen;const m=live({[hook]:async m=>{seen=await failingRun(m,state,()=>runClose(m,'pre-close'))}});await finishPrepare(m);assert.equal(seen.status,'FAIL');assert.equal(seen.mode,'failover-prep');assert.equal(m.store.has('mode')&&m.store.get('mode').closeOwner,undefined)});
 await test('day-close: a gate failure before CloseMode leaves the prepare running',async()=>{let seen;const m=live({PollBoot:async m=>{const now=m.now;const r=await replay(readDoc('day-close'),m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString(),rdsStop:'self',parkEip:'od'},3000,'bad-input');seen={status:r.status,mode:mode(m)};m.now=now}});await finishPrepare(m);assert.equal(seen.status,'FAIL');assert.equal(seen.mode,'failover-prep')});
 await test('day-close: a CloseMode refused during a prepare leaves it running and proves nothing',async()=>{let seen;const m=live({PollBoot:async m=>{seen=await failingRun(m,'CloseMode',()=>runClose(m,'refused'))}});await finishPrepare(m);assert.equal(seen.status,'FAIL');assert.equal(seen.error,'Runtime.Failed');assert.equal(seen.mode,'failover-prep');assert.equal(seen.lease,undefined)});
 await test('day-close: after CloseMode a real failure ends degraded with its lease released, and a later close can finish',async()=>{const m=closing(closeFixture({childNoChange:false,failAt:'ScaleZero'}));failedClose(await runClose(m),m);assert.equal(m.o.desired,1);delete m.o.failAt;m.now+=60000;const r=await runClose(m,'next-close');assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));off(m)});
 await test('day-close: a lost CloseMode response is proved by its own owner and the close continues',async()=>{const m=lostResponse(closing(closeFixture({childNoChange:false})));const r=await runClose(m);assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));assert.ok(m.trace.includes('CloseConfirmed'));off(m)});
 await test('day-close: a lost response with the outcome unreadable fails with no further write',async()=>{const m=lostResponse(closeFixture({midHook:async(s,x)=>{if(s==='ReadCloseOutcome')x.o.failAt='ReadCloseOutcome'}}));const r=await runClose(m);assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.at(-2),'ReadCloseOutcome');assert.equal(mode(m),'day-close');assert.equal(awsWrites(m).length,0);assert.equal(lease(m),undefined)});
 await test('day-close: a mode closed by another run is not claimed',async()=>{const m=closeFixture();m.store.get('mode').state.S='day-close';m.store.get('mode').closeOwner={S:'arn:x:execution:MOCK:first'};m.store.get('mode').closeUntil={N:String(fixed+3600000)};const r=await runClose(m,'second');assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.at(-2),'CloseOutcome');assert.equal(m.store.get('mode').closeOwner.S,'arn:x:execution:MOCK:first');assert.equal(awsWrites(m).length,0);assert.ok(!m.store.has('lock#runtime'));assert.equal(mode(m),'day-close')});
 await test('day-close: an expired close can be taken over',async()=>{const m=closing(closeFixture({childNoChange:false}));const md=m.store.get('mode');md.state.S='day-close';md.closeOwner={S:'arn:x:execution:MOCK:dead'};md.closeUntil={N:String(fixed-1)};const r=await runClose(m,'takeover');assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));off(m)});
 await test('day-close: the same run key twice closes once',async()=>{const m=closing(closeFixture({childNoChange:false}));const key=new Date(m.now).toISOString();assert.equal((await runClose(m,'one',key)).status,'PASS');const before=m.writes.length;const r=await runClose(m,'two',key);assert.equal(r.status,'FAIL');assert.equal(m.writes.length,before);assert.equal(mode(m),'off')});
 await test('day-close: a FinalSnapshotGate mismatch releases its own lease, never ends off, and a later close can finish',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadTaskDefinition'&&!x.bad){x.bad=true;x.o.badSha=true}});const r=await runClose(m);failedClose(r,m);assert.ok(m.trace.includes('FinalSnapshotGate'));assert.ok(!m.trace.includes('OffMode'));assert.equal(m.o.desired,0);assert.equal(m.o.holder,od);m.o.badSha=false;m.now+=60000;const next=await runClose(m,'next-close');assert.equal(next.status,'PASS',m.trace.slice(-6).join(','));off(m)});
 await test('day-close: a read error before FinalSnapshotGate takes the same path',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadAddress'&&!x.failed){x.failed=true;x.o.failAt='FinalReadAddress'}});failedClose(await runClose(m),m);assert.ok(!m.trace.includes('OffMode'))});
 await test('day-close: an AccessDenied on a final read takes the same path',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadRds'){x.o.failAt='FinalReadRds';x.o.error='Rds.AccessDeniedException'}});failedClose(await runClose(m),m)});
 await test('day-close: a FinalInvariant mismatch never ends off',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadAddress'&&!x.moved){x.moved=true;x.o.holder=''}});failedClose(await runClose(m),m);assert.ok(m.trace.includes('FinalInvariant'));assert.ok(!m.trace.includes('OffMode'))});
 await test('day-close: OffMode failing after the gate passed does not end off',async()=>{const m=closing(closeFixture({childNoChange:false,failAt:'OffMode'}));failedClose(await runClose(m),m);assert.ok(m.trace.includes('FinalInvariant'))});
 await test('day-close: another run holding the lease is never taken over, at the start or at the end',async()=>{const m=closeFixture();foreignLease(m,9000000);const before=structuredClone(m.store.get('lock#runtime'));const r=await runClose(m);assert.equal(r.error,'Runtime.Failed');assert.deepEqual(m.store.get('lock#runtime'),before);assert.equal(mode(m),'day-close');assert.equal(awsWrites(m).length,0);assert.equal(m.trace.at(-2),'FailureLeaseChoice');const f=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='ReacquireFinal'&&!x.taken){x.taken=true;foreignLease(x,9000000)}});const q=await runClose(f);assert.equal(q.error,'Runtime.Failed');assert.equal(lease(f),'guard');assert.equal(mode(f),'day-close');assert.ok(!f.trace.includes('OffMode'))});
 await test('day-close: a lease busy for the whole wait that frees at the end still cleans up',async()=>{const m=closeFixture({midHook:async(s,x)=>{if(s==='ReadFailureLease')x.store.delete('lock#runtime')}});foreignLease(m,9000000);failedClose(await runClose(m),m);assert.equal(awsWrites(m).length,0)});
 await test('day-close: a lease expired before the final re-acquire is replaced by its own',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='ReacquireFinal'&&!x.old){x.old=true;foreignLease(x,-1)}});const r=await runClose(m);assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));off(m)});
 await test('day-close: od-standby failing during a close still leaves it to finish, and the close keeps its owner',async()=>{const {m,standbyResult,closeResult}=await crossedClose();assert.equal(standbyResult.status,'FAIL');assert.equal(closeResult.status,'PASS');off(m);assert.ok(m.store.get('mode').closeOwner.S.endsWith(':close'))});
 await test('day-close: the park child failing ends the close degraded with no lease left',async()=>{const m=closing(closeFixture({childNoChange:true}),async(s,x)=>{if(s==='WaitPark')x.never=true});m.o.midHook=(h=>async(s,x)=>{await h(s,x);if(s==='ReadPark'&&!x.parkFailed){x.parkFailed=true;x.o.childNoChange=true;const f=x.o.failAt,e=x.o.error;x.o.failAt='Associate';x.o.error='Ec2.UnauthorizedOperation';const n=x.now;await guardRun(x,{trigger:'manual',scheduledTime:'park-child',intent:'park-od'},'park');x.o.failAt=f;x.o.error=e;x.now=n}})(m.o.midHook);const r=await runClose(m);assert.equal(r.error,'Runtime.Failed');assert.equal(mode(m),'degraded');assert.equal(lease(m),undefined);assert.ok(m.trace.includes('ParkChoice'));assert.ok(!m.trace.includes('OffMode'))});
 await test('day-close: the park never observed also takes the failure path',async()=>{const m=closing(closeFixture({childNoChange:true}));const r=await runClose(m);assert.equal(r.error,'Runtime.Failed');assert.equal(mode(m),'degraded');assert.equal(lease(m),undefined);assert.ok(!m.trace.includes('OffMode'))});
 await test('day-close: a tick and host changes during a close do not disturb it',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='ReadDrain'&&!x.ticked){x.ticked=true;const n=x.now,b=x.writes.length;const r=await guardRun(x,reconcile(x,'during-close'),'tick');x.tick={status:r.status,mode:mode(x),writes:x.writes.length-b};x.now=n;x.o.spots=[]}});const r=await runClose(m);assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));assert.equal(m.tick.mode,'day-close');off(m)});
 for(const[label,set]of[['maintenance',m=>m.store.set('maintenance',{pk:{S:'maintenance'}})],['arming off',m=>{m.store.get('mode').enabled.BOOL=false}]]){
  await test('day-close: '+label+' before the final re-acquire stops every write and takes no lease',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='ReacquireFinal'&&!x.set){x.set=true;set(x)}});const r=await runClose(m);assert.equal(r.status,'FAIL');assert.equal(mode(m),'day-close');assert.equal(lease(m),undefined);assert.ok(!m.trace.includes('OffMode'))});
  await test('day-close: '+label+' while the lease is held keeps the fence: the failed release is reported',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadInstances'&&!x.set){x.set=true;set(x)}});const r=await runClose(m);assert.equal(r.error,'Runtime.ReleaseFailed');assert.equal(mode(m),'day-close');assert.equal(lease(m),'close');assert.ok(m.trace.includes('ReleaseFailed'));assert.equal(m.store.get('run#day-close#'+new Date(fixed).toISOString())?.pk?.S!==undefined,true)})}
 await test('day-close: a failed release on the normal path is never a success',async()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='OffMode'&&!x.set){x.set=true}if(s==='Release'&&x.set&&!x.gone){x.gone=true;x.store.set('maintenance',{pk:{S:'maintenance'}})}});const r=await runClose(m);assert.equal(r.error,'Runtime.ReleaseFailed');assert.notEqual(r.status,'PASS');assert.equal(mode(m),'off')});
 await test('day-close: past its write window nothing more is written',async()=>{const seconds=workflowWindow('day-close'),real={write_window_ms:seconds*1000,lease_ms:(seconds+600)*1000};const m=closeFixture({midHook:async(s,x)=>{if(s==='ReadDrain'&&!x.late){x.late=true;x.now+=seconds*1000;x.o.spots=[];x.o.odState='stopped'}}});const r=await runClose(m,'late',undefined,readDoc('day-close',real));assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='modifyNetworkInterfaceAttribute'));assert.ok(!m.trace.includes('OffMode'));assert.equal(lease(m),'late')});
 await test('day-close: the mode transactions accept only day-close',async()=>{const d=readDoc('day-close').States;for(const n of ['MarkDegraded','ReacquireFailure']){const mode=d[n].Arguments.TransactItems.map(x=>x.Update??x.ConditionCheck).find(x=>x?.Key?.pk?.S==='mode');const values=Object.entries(mode.ExpressionAttributeValues).filter(([k])=>/^:s\d+$/.test(k)).map(([,v])=>v.S);assert.deepEqual(values,['day-close'],n)}assert.ok(!JSON.stringify(d.FailureModeChoice).includes('failover-prep'))});
 // REHEARSAL-20261122: the park child moves the EIP after ReleasePark; a read in between is unassociated (no InstanceId).
 const parkRun=async(onRead,extra={})=>{let reads=0;const m=closing(closeFixture(extra),async(s,x)=>{if(s==='ReadPark'){reads++;onRead(x,reads)}});const r=await runClose(m);return {m,r,reads}};
 await test('day-close: an unassociated EIP read while the park child works is read again, then the close goes on',async()=>{const {m,r,reads}=await parkRun((x,n)=>{x.o.holder=n<=2?'':OD});assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(reads,3);assert.ok(m.trace.includes('OffMode'));assert.equal(m.store.get('mode').state.S,'off');assert.equal(m.o.dbStatus,'stopping');assert.equal(m.store.has('lock#runtime'),false)});
 await test('day-close: an EIP that never reaches the On-Demand host fails after 8 reads with the lease released',async()=>{const {m,r,reads}=await parkRun(x=>{x.o.holder=''});assert.equal(r.error,'Runtime.Failed');assert.equal(reads,8);assert.ok(!m.trace.includes('OffMode'));assert.ok(!m.writes.some(w=>w.operation==='stopDBInstance'));assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(m.store.has('lock#runtime'),false)});
 await test('day-close: a holder other than the On-Demand host is never accepted',async()=>{const {m,r,reads}=await parkRun(x=>{x.o.holder=SPOT});assert.equal(r.error,'Runtime.Failed');assert.equal(reads,8);assert.ok(!m.trace.includes('OffMode'))});
 await test('day-close: a failed EIP read is a failure, not an unassociated holder',async()=>{const {m,r,reads}=await parkRun(()=>{},{failAt:'ReadPark',error:'Ec2.UnauthorizedOperation'});assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.filter(x=>x==='ReadPark').length,1,'entered once, never polled again');assert.equal(reads,3,'one call and the two READ_RETRY attempts');assert.ok(!m.trace.includes('OffMode'))});
 await test('day-close: ReadPark reads an unassociated or missing address as holder empty, never undefined',async()=>{const x=readDoc('day-close').States.ReadPark.Assign.actualHolder;assert.equal(await evaluate(x,{states:{result:{Addresses:[{AllocationId:'eipalloc-x'}]}}}),'');assert.equal(await evaluate(x,{states:{result:{Addresses:[]}}}),'');assert.equal(await evaluate(x,{states:{result:{Addresses:[{AllocationId:'eipalloc-x',InstanceId:OD}]}}}),OD)});
 await test('day-close: no edge ends in Failed with its lease held, except the failure path itself',async()=>{const d=readDoc('day-close').States;for(const n of ['FinalSnapshotGate','ParkChoice','BootstrapBusy','FinalInvariant','NightRdsChoice','DrainChoice'])assert.equal(d[n].Default,'Failure',n);for(const n of ['ReacquireClose','ReacquireFinal']){assert.deepEqual(d[n].Catch.map(c=>c.Next),[n+'LeaseRead','Failure'],n);assert.deepEqual(d[n].Catch[1].ErrorEquals,['States.ALL'],n);for(const r of ['LeaseRead','ModeRead','MaintenanceRead'])assert.deepEqual(d[n+r].Catch.map(c=>c.Next),['Failure'],n+r);assert.equal(d[n+'LeaseWaitChoice'].Default,'Failure',n)}for(const n of ['Release','ReleasePark','ReleaseNightWait'])assert.equal(d[n].Catch[0].Next,'ReleaseFailed',n)});
}

// Four-phase same-store recovery fixture: the first API write took effect, but its response was lost and Failure recorded degraded.
export async function caughtResponseLossFixture(){
 const md=fixture().store.get('mode');md.state.S='failover-prep';const od=vars.od_instance_id,td='arn:aws:ecs:ap-northeast-1:111111111111:task-definition/ec-portfolio-demo-api:42';
 const m=fixture({mode:md,holder:'',odState:'running',odPublic:true,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-60000)},starts:{N:'1'}},ready:{[od]:{pk:{S:'ready#'+od},instanceId:{S:od},sha:{S:vars.expected_image_sha},taskDefinition:{S:td},validUntil:{N:String(fixed+600000)}}},failAt:'Associate',error:'Ec2.MockResponseLostException',midHook:async(st,m)=>{if(st==='Associate')m.o.holder=od}});
 const first=await replay(readDoc('origin-guard'),m,{trigger:'manual',scheduledTime:'manual-response-lost-first',intent:'promote-od'});assert.equal(first.status,'FAIL');assert.equal(m.o.holder,od);assert.equal(m.store.get('mode').state.S,'degraded');
 delete m.o.failAt;delete m.o.midHook;m.now+=1800000;assert.ok(Number(m.store.get('day#2026-10-21').odDeadline.N)>m.now);assert.ok(Number(m.store.get('ready#'+od).validUntil.N)<m.now);return m;
}

// P3-a6. A parent and its origin-guard child run CONCURRENTLY on one store: the child is started by the parent's call of `start`
// and blocked inside its own call of `hold`, holding the lease it took at Bootstrap, until `release(state, count)` is true for a
// parent call; the child then runs to its end before that call proceeds. Earlier tests ran a child inside a single parent call,
// so its lease was always gone when the parent re-acquired. Time spent by either run is shared, as in the other race tests.
export const CHILD_ARN='arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:child';
export const LEASE_HANDOFF={'day-open':{ReacquireSmoke:'PromoteSpot'},'od-standby':{ReacquireEarly:'EarlyParking',ReacquireE2e:'PromoteOd',ReacquireFailback:'RequestFailback',ReacquireRestore:'RestoreRequest'},'day-close':{ReacquireClose:'ParkEip',ReacquireFinal:'ParkEip'}};
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r});return {promise,resolve}};
export async function handoff({doc,m,input,start,childInput,hold,release=()=>false,parentName='parent'}){
 const reached=deferred(),gate=deferred();let child=null,started=false,held=false,released=false,leaseAtHold=null;const calls={};
 const before=m.o.midHook;
 m.o.midHook=async(state,x)=>{
  if(before)await before(state,x);
  calls[state]=(calls[state]??0)+(x.attempt?0:1);
  if(held&&!released&&release(state,calls[state],x)){released=true;gate.resolve();await child}
  if(state===hold&&started&&!held){held=true;leaseAtHold=x.store.get('lock#runtime')?.owner?.S?.split(':').pop()??null;reached.resolve();await gate.promise}
  if(state===start&&!started){started=true;child=replay(readDoc('origin-guard'),x,childInput,1500,'child');await Promise.race([reached.promise,child])}
 };
 const parent=await replay(doc,m,input,3000,parentName);
 gate.resolve();const childResult=child?await child:null;m.o.midHook=before;
 return {parent,child:childResult,leaseAtHold,waits:n=>m.trace.filter(s=>s===n+'LeaseWait').length,calls};
}
const rehearsalMode=(state,armedForMs=3*3600000)=>{const md=fixture().store.get('mode');md.state.S=state;md.armedUntil.S=new Date(fixed+armedForMs).toISOString();return md};
export const parkInput=(parent='parent')=>({trigger:'manual',scheduledTime:'manual-arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:'+parent+'-ParkEip',intent:'park-od'});
const selfClose={trigger:'manual',scheduledTime:'manual-rehearsal-close',rdsStop:'self',parkEip:'od'};
// The rehearsal's close: the failover left the EIP on OD, so the child's park moves nothing and only holds the lease.
export const odHeldClose=(extra={})=>{const m=fixture({mode:rehearsalMode('od-active',extra.armedForMs),holder:vars.od_instance_id,odState:'running',odPublic:true,desired:1,spots:['i-00000000000000002'],childNoChange:true,...extra});const before=m.o.midHook;m.o.midHook=async(s,x)=>{if(before)await before(s,x);if(s==='ReadNightRds')x.o.dbStatus='stopping'};return m};
export const closeHandoff=(m,over={})=>handoff({doc:readDoc('day-close'),m,input:selfClose,start:'ReadPark',childInput:parkInput(),hold:'ReReadTarget',...over});
// The wait decision of one hand-off as a table: a base where the expected child holds an unexpired lease, the cases that
// must still wait and the cases that must not, each changing one input. The mutation run reuses it.
export function handoffDecisions(doc,name,n){
 const choice=doc.States[n+'LeaseWaitChoice'],waits=n[0].toLowerCase()+n.slice(1)+'LeaseWaits',me='arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:parent';
 const states=JSON.parse(readDoc(name).States[n+'LeaseWaitChoice'].Choices[0].Condition.match(/\$modeNow\.state\.S in (\[[^\]]*\])/)[1]);
 const mode={pk:{S:'mode'},enabled:{BOOL:true},scope:{S:'rehearsal'},approvalRef:{S:'MOCK-offline'},armedUntil:{S:new Date(fixed+3600000).toISOString()},state:{S:states[0]},closeOwner:{S:me}};
 const base=()=>({[waits]:0,redrive:0,writeUntil:fixed+3600000,maintenanceNow:false,childArn:CHILD_ARN,leaseNow:{pk:{S:'lock#runtime'},owner:{S:CHILD_ARN},expiresAt:{N:String(fixed+2400000)}},modeNow:structuredClone(mode),mode:structuredClone(mode),states:{context:{Execution:{Id:me}}}});
 const decide=async(edit,now=fixed)=>{const b=base();edit(b);return evaluate(choice.Choices[0].Condition,b,now)};
 const accepted=[['the expected child holds',()=>{}],['the lease is already free',b=>{b.leaseNow={}}],['writeUntil just far enough',b=>{b.writeUntil=fixed+20001+vars.write_margin_ms}],
  ...states.map(st=>['mode '+st,b=>{b.modeNow.state.S=st}])];
 const refused=[['another execution',b=>{b.leaseNow.owner.S='arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:other'}],['the child lease expired',b=>{b.leaseNow.expiresAt.N=String(fixed-1)}],['no child started',b=>{b.childArn='';b.leaseNow.owner.S=''}],
  ['maintenance',b=>{b.maintenanceNow=true}],['six waits done',b=>{b[waits]=6}],['redriven',b=>{b.redrive=1}],['writeUntil too near',b=>{b.writeUntil=fixed+20000+vars.write_margin_ms}],
  ['mode gone',b=>{b.modeNow={}}],['disabled',b=>{b.modeNow.enabled.BOOL=false}],['another approval',b=>{b.modeNow.approvalRef.S='OTHER'}],['another scope',b=>{b.modeNow.scope.S='production'}],
  ['another state',b=>{b.modeNow.state.S='degraded'}],['re-armed',b=>{b.modeNow.armedUntil.S=new Date(fixed+7200000).toISOString()}],['arming ends inside the wait',b=>{b.modeNow.armedUntil.S=b.mode.armedUntil.S=new Date(fixed+19999).toISOString()}]];
 if(name==='day-close')refused.push(['another close owns the mode',b=>{b.modeNow.closeOwner.S='arn:x:execution:MOCK:other-close'}]);
 return {decide,accepted,refused};
}
async function leaseHandoffTests(test){
 const od=vars.od_instance_id,spot='i-00000000000000002',mode=m=>m.store.get('mode').state.S,owner=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop();
 const passed=(r,label)=>{assert.equal(r.parent.status,'PASS',label+' '+JSON.stringify(r.parent.error));assert.equal(r.child.status,'PASS',label+' child');assert.equal(r.leaseAtHold,'child',label+' the child held the lease')};
 const off=m=>{assert.equal(mode(m),'off');assert.equal(m.o.desired,0);assert.equal(m.o.odState,'stopped');assert.equal(m.o.odPublic,false);assert.equal(m.o.holder,od);assert.equal(owner(m),undefined)};
 await test('lease hand-off: each re-acquire after an origin-guard child waits for that child, and only on a refused transaction',async()=>{
  for(const[name,table]of Object.entries(LEASE_HANDOFF)){const s=readDoc(name).States;
   for(const[n,child]of Object.entries(table)){
    assert.deepEqual(s[child].Assign,{childArn:'{% $states.result.ExecutionArn %}'},n);
    assert.equal(s[n].Catch.length,2,n);assert.deepEqual(s[n].Catch[0],{ErrorEquals:['DynamoDb.TransactionCanceledException'],Next:n+'LeaseRead'},n);assert.deepEqual(s[n].Catch[1].ErrorEquals,['States.ALL'],n);
    const failure=s[n].Catch[1].Next;assert.equal(failure,name==='day-close'?'Failure':'Failed',n);
    for(const r of ['LeaseRead','ModeRead','MaintenanceRead']){assert.equal(s[n+r].Resource,'arn:aws:states:::dynamodb:getItem',n+r);assert.deepEqual(s[n+r].Catch,[{ErrorEquals:['States.ALL'],Next:failure}],n+r)}
    assert.deepEqual([s[n+'LeaseRead'].Arguments.Key.pk.S,s[n+'ModeRead'].Arguments.Key.pk.S,s[n+'MaintenanceRead'].Arguments.Key.pk.S],['lock#runtime','mode','maintenance'],n);
    assert.equal(s[n+'LeaseWaitChoice'].Choices.length,1,n);assert.equal(s[n+'LeaseWaitChoice'].Choices[0].Next,n+'LeaseWaitCount',n);assert.equal(s[n+'LeaseWaitChoice'].Default,failure,n);
    assert.equal(s[n+'LeaseWait'].Seconds,20,n);assert.equal(s[n+'LeaseWait'].Next,n,n);
    // the wait path writes nothing: reads, a choice, a counter and a wait, then the same re-acquire transaction
    assert.deepEqual(['LeaseRead','ModeRead','MaintenanceRead','LeaseWaitChoice','LeaseWaitCount','LeaseWait'].map(x=>s[n+x].Type),['Task','Task','Task','Choice','Pass','Wait'],n);
   }
   assert.deepEqual(Object.keys(s).filter(x=>/^Reacquire[A-Za-z0-9]+$/.test(x)&&(s[x].Catch??[]).some(c=>c.Next===x+'LeaseRead')).sort(),Object.keys(table).sort(),name+': no other re-acquire waits');
  }
  for(const name of ['origin-guard','ready-check'])assert.ok(!Object.keys(readDoc(name).States).some(x=>/LeaseWait/.test(x)),name);
  // the address keeps one writer
  for(const name of names)assert.equal(Object.values(readDoc(name).States).some(x=>(x.Resource??'').endsWith(':associateAddress')),name==='origin-guard',name);
 });
 // The wait decision on the real JSONata of every hand-off, one condition at a time.
 await test('lease hand-off: the wait decision waits only for an absent lease or the unexpired lease of the expected child',async()=>{
  for(const[name,table]of Object.entries(LEASE_HANDOFF))for(const n of Object.keys(table)){
   const d=handoffDecisions(readDoc(name),name,n);
   for(const[label,edit]of d.accepted)assert.equal(await d.decide(edit),true,n+' '+label);
   for(const[label,edit]of d.refused)assert.equal(await d.decide(edit),false,n+' '+label);
  }
 });
 await test('lease hand-off: the rehearsal close waits while the child holds the lease through WaitStable, then closes',async()=>{
  const m=odHeldClose();const r=await closeHandoff(m,{release:(s,c)=>s==='ReacquireClose'&&c===4});
  passed(r,'close');off(m);assert.equal(r.waits('ReacquireClose'),3);assert.equal(r.calls.ReacquireClose,4);assert.equal(m.o.dbStatus,'stopping');assert.ok(m.trace.includes('OffMode'));
 });
 await test('lease hand-off: the parent re-acquires first, the child takes the lease during NightWait, ReacquireFinal waits for it',async()=>{
  const m=odHeldClose();const r=await closeHandoff(m,{start:'ReadNightRds',release:(s,c)=>s==='ReacquireFinal'&&c===2});
  passed(r,'late child');off(m);assert.equal(r.waits('ReacquireClose'),0);assert.equal(r.waits('ReacquireFinal'),1);
 });
 await test('lease hand-off: a child whose Bootstrap meets the parent lease waits, takes it after ReleaseNightWait, and the close still ends off',async()=>{
  const m=odHeldClose();const parked=deferred(),freed=deferred(),atHold=deferred(),gate=deferred();let child,boots=0;const before=m.o.midHook;
  m.o.midHook=async(s,x)=>{if(before)await before(s,x);
   if(s==='ReadRdsBeforeStop'&&!child){child=replay(readDoc('origin-guard'),x,parkInput(),1500,'child');await Promise.race([parked.promise,child])}
   else if(s==='Bootstrap'&&child&&!x.attempt&&++boots===2){parked.resolve();await freed.promise}
   else if(s==='ReadNightRds'&&boots===2&&!m.freed){m.freed=true;freed.resolve();await atHold.promise}
   else if(s==='ReReadTarget'){m.ownerAtHold=owner(x);atHold.resolve();await gate.promise}
   else if(s==='ReacquireFinal'&&m.freed&&!m.let){m.seen=(m.seen??0)+1;if(m.seen===2){m.let=true;gate.resolve();await child}}};
  const r=await replay(readDoc('day-close'),m,selfClose,3000,'parent');gate.resolve();const c=await child;
  assert.equal(r.status,'PASS',JSON.stringify(r.error));assert.equal(c.status,'PASS');assert.equal(m.ownerAtHold,'child');assert.ok(m.trace.includes('BootstrapBusy'));assert.equal(m.trace.filter(x=>x==='ReacquireFinalLeaseWait').length,1);off(m);
 });
 await test('lease hand-off: a close that moves the EIP waits through the child WaitAddress',async()=>{
  const m=fixture({mode:rehearsalMode('spot-active'),holder:spot,odState:'stopped',desired:1,spots:[spot],childNoChange:true,midHook:async(s,x)=>{if(s==='ReadDrain'&&x.o.spots.length===0)x.o.holder='';if(s==='ReadNightRds')x.o.dbStatus='stopping'}});
  const r=await closeHandoff(m,{hold:'VerifyAddress',release:(s,c)=>s==='ReacquireClose'&&c===2});
  passed(r,'move');off(m);assert.equal(m.calls.filter(x=>x.state==='Associate').length,1);assert.equal(r.waits('ReacquireClose'),1);
 });
 await test('lease hand-off: day-open waits for PromoteSpot to finish, then runs its end-to-end smoke',async()=>{
  const m=fixture({childNoChange:true});const r=await handoff({doc:readDoc('day-open'),m,input:{trigger:'manual',scheduledTime:'manual-open'},start:'PollPromotion',childInput:{trigger:'manual',scheduledTime:'manual-open-PromoteSpot',intent:'promote-spot',target:spot},hold:'VerifyAddress',release:(s,c)=>s==='ReacquireSmoke'&&c===2});
  passed(r,'open');assert.equal(mode(m),'spot-active');assert.equal(m.o.holder,spot);assert.equal(r.waits('ReacquireSmoke'),1);assert.ok(m.calls.some(x=>x.state==='SpotEndToEnd'));assert.equal(owner(m),undefined);
 });
 await test('lease hand-off: od-standby waits for PromoteOd to finish, then runs its end-to-end proof',async()=>{
  // as in the lease race tests, the Spot holder is ending, so the child promotes OD
  const m=raceFixture([readyResult()],{ReadOdPromotion:async m=>{m.o.spotState='shutting-down'}},{holder:raceSpot});const r=await handoff({doc:readDoc('od-standby'),m,input:prepareInput(),start:'ReadOdPromotion',childInput:{trigger:'manual',scheduledTime:'manual-standby-PromoteOd',intent:'promote-od'},hold:'VerifyAddress',release:(s,c)=>s==='ReacquireE2e'&&c===2});
  passed(r,'standby');assert.equal(mode(m),'od-active');assert.equal(m.o.holder,od);assert.equal(r.waits('ReacquireE2e'),1);assert.ok(m.calls.some(x=>x.state==='OdEndToEnd'));assert.equal(owner(m),undefined);
 });
 await test('lease hand-off: a child that already ended costs no wait',async()=>{
  const m=odHeldClose();const r=await closeHandoff(m,{hold:'never'});
  assert.equal(r.parent.status,'PASS');assert.equal(r.child.status,'PASS');assert.equal(r.waits('ReacquireClose'),0);off(m);
 });
 const stopped=(r,m,label)=>{assert.equal(r.parent.status,'FAIL',label);assert.equal(r.waits('ReacquireClose'),0,label+' no wait');assert.ok(!m.trace.includes('OffMode'),label);assert.notEqual(mode(m),'off',label)};
 await test('lease hand-off: a lease of any other execution is never waited for or touched',async()=>{
  // control: with no other run the close takes its lease back at once
  const m=odHeldClose();const r=await closeHandoff(m,{start:'never'});
  // a foreign run takes the lease right after ReleasePark
  const m2=odHeldClose({midHook:async(s,x)=>{if(s==='ReadPark'&&!x.taken){x.taken=true;foreignLease(x,600000)}}});
  const r2=await closeHandoff(m2,{start:'never'});
  stopped(r2,m2,'foreign');assert.equal(owner(m2),'guard');assert.equal(mode(m2),'day-close');assert.equal(r.parent.status,'PASS');
 });
 await test('lease hand-off: a child that never lets go is waited for six times, then the close fails as before',async()=>{
  const m=odHeldClose();const r=await closeHandoff(m);
  assert.equal(r.parent.status,'FAIL');assert.equal(r.parent.error,'Runtime.Failed');assert.equal(r.waits('ReacquireClose'),6);assert.equal(r.calls.ReacquireClose,7);
  assert.equal(r.child.status,'PASS');assert.equal(mode(m),'day-close');assert.ok(!m.trace.includes('OffMode'));assert.ok(!m.writes.some(x=>x.operation==='stopDBInstance'));
 });
 await test('lease hand-off: a child failing during the wait marks the close degraded and the parent stops without a wait more',async()=>{
  const m2=odHeldClose();let failing=false;const before=m2.o.midHook;m2.o.midHook=async(s,x)=>{if(before)await before(s,x);if(s==='StableReadRds'&&(!failing||x.attempt)){failing=true;throw Object.assign(Error('mock child read failure, on every READ_RETRY attempt'),{awsError:'States.TaskFailed'})}};
  const r2=await closeHandoff(m2,{release:(s,c)=>s==='ReacquireClose'&&c===2});
  assert.equal(r2.child.status,'FAIL');assert.equal(mode(m2),'degraded');assert.equal(r2.parent.status,'FAIL');assert.equal(r2.waits('ReacquireClose'),1);assert.equal(owner(m2),undefined);
 });
 for(const[label,edit,armedForMs]of[
  ['the arming ends inside the wait',(x)=>{x.now=Date.parse(x.store.get('mode').armedUntil.S)-10000},3600000],
  ['maintenance starts',(x)=>{x.store.set('maintenance',{pk:{S:'maintenance'}})}],
  ['the approval changes',(x)=>{x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'}],
  ['another close takes the mode',(x)=>{x.store.get('mode').closeOwner.S='arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:other-close'}],
  ['writeUntil comes near',(x)=>{x.now=fixed+vars.write_window_ms-30000}]])
  await test('lease hand-off: '+label+' while the child holds the lease: the close stops at once',async()=>{
   const m=odHeldClose({armedForMs});let done=false;const r=await closeHandoff(m,{release:(s,c,x)=>{if(s==='ReacquireCloseLeaseRead'&&!done){done=true;edit(x)}return false}});
   stopped(r,m,label);assert.equal(r.calls.ReacquireClose,1);
  });
 await test('lease hand-off: an access error at the re-acquire never reads or waits',async()=>{
  const m=odHeldClose({failAt:'ReacquireClose',error:'DynamoDb.AccessDeniedException'});const r=await closeHandoff(m,{start:'never'});
  stopped(r,m,'access');assert.ok(!m.calls.some(x=>x.state==='ReacquireCloseLeaseRead'));
 });
}
// The database start as day-open's polls see it: one status per PollRds, then the last one. REHEARSAL-20261115 saw starting
// six times and then configuring-enhanced-monitoring, where the open ended; three minutes later the database was backing-up.
export const RDS_START_PENDING=['starting','stopped','configuring-enhanced-monitoring','backing-up','upgrading'];
export const rdsStart=(statuses,extra={})=>{let poll=0;return fixture({dbStatus:'stopped',rdsNeverReady:true,...extra,midHook:async(state,m)=>{if(state!=='PollRds'||m.inner||m.attempt)return;const n=++poll;m.o.dbStatus=statuses[Math.min(n,statuses.length)-1];if(extra.onPoll)await extra.onPoll(n,m)}})};
export const rdsPolls=m=>m.calls.filter(x=>x.state==='PollRds'&&!x.attempt).length;
async function rdsStartTests(test){
 const spot='i-00000000000000002',observed=[...Array(6).fill('starting'),'configuring-enhanced-monitoring'];
 const open=(m,key='manual-rds-start',execution='test')=>replay(readDoc('day-open'),m,{trigger:'manual',scheduledTime:key},1500,execution);
 const lease=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop(),mode=m=>m.store.get('mode').state.S;
 const starts=m=>m.writes.filter(x=>x.operation==='startDBInstance').length,capacity=m=>m.writes.filter(x=>x.operation==='setDesiredCapacity').length;
 const opened=(r,m,polls)=>{assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(rdsPolls(m),polls);assert.equal(m.trace.indexOf('OpenMode'),m.trace.lastIndexOf('RdsAvailable')+1);assert.equal(m.o.dbStatus,'available');assert.equal(starts(m),1);assert.equal(m.o.holder,spot);assert.equal(mode(m),'spot-active');assert.equal(lease(m),undefined)};
 const refused=(r,m,polls,started=1)=>{assert.equal(r.status,'FAIL',m.trace.join(','));assert.equal(r.error,'Runtime.Failed');assert.equal(rdsPolls(m),polls);assert.ok(!m.trace.includes('OpenMode'));assert.equal(capacity(m),0);assert.equal(starts(m),started);assert.equal(mode(m),'off');assert.equal(lease(m),undefined)};
 await test('RDS start: the statuses of 2026-11-15 are polled again and the open goes on at available',async()=>{const m=rdsStart([...observed,'available']);opened(await open(m),m,8)});
 await test('RDS start: a backup after the start is polled again, and only available goes on',async()=>{const m=rdsStart([...observed,'backing-up','backing-up','available']);opened(await open(m),m,10)});
 await test('RDS start: stopped just after the start is still polled again',async()=>{const m=rdsStart(['stopped','starting','available']);opened(await open(m),m,3)});
 await test('RDS start: the definition waits for exactly the observed statuses, inside the same bounds, and only available opens',async()=>{
  const s=readDoc('day-open').States,c=s.RdsAvailable;assert.equal(c.Default,'Failure');assert.deepEqual(c.Choices.map(x=>x.Next),['OpenMode','WaitRds']);
  assert.equal(c.Choices[0].Condition,"{% $dbStatus='available' and $millis()<=$rdsWaitUntil %}");
  assert.equal(c.Choices[1].Condition,'{% $dbStatus in '+JSON.stringify(RDS_START_PENDING).replaceAll('"',"'")+' and $polls<40 and $millis()<$rdsWaitUntil %}');
  assert.equal(s.WaitRds.Seconds,30);assert.equal(s.StartRds.Assign.rdsWaitUntil,'{% $millis()+1200000 %}');assert.deepEqual(s.RdsChoice.Choices.map(x=>[x.Condition,x.Next]),[["{% $db.DbInstanceStatus='available' %}",'OpenMode'],["{% $db.DbInstanceStatus='stopped' %}",'FenceStartRds']]);
  const into=n=>Object.entries(s).filter(([,x])=>[x.Next,x.Default,...(x.Choices??[]).map(y=>y.Next),...(x.Catch??[]).map(y=>y.Next)].includes(n)).map(([k])=>k).sort();
  assert.deepEqual(into('OpenMode'),['RdsAvailable','RdsChoice']);assert.deepEqual(into('WaitRds'),['RdsAvailable','StartRds']);assert.deepEqual(into('StartRds'),['FenceStartRds']);
 });
 for(const status of RDS_START_PENDING)await test('RDS start: '+status+' that never ends stops at the 40 polls with no capacity',async()=>{const m=rdsStart([status]);refused(await open(m),m,40)});
 await test('RDS start: the last poll inside the 20 minutes may still open',async()=>{const m=rdsStart([...Array(39).fill('configuring-enhanced-monitoring'),'available']);opened(await open(m),m,40)});
 await test('RDS start: a status that is polled again cannot pass the 20 minutes',async()=>{const m=rdsStart(['configuring-enhanced-monitoring'],{onPoll:async(n,m)=>{m.now+=420000}});refused(await open(m),m,3)});
 await test('RDS start: available after the 20 minutes is still a failure',async()=>{const m=rdsStart(['configuring-enhanced-monitoring','backing-up','available'],{onPoll:async(n,m)=>{if(n===3)m.now+=1200001}});refused(await open(m),m,3)});
 for(const status of ['failed','stopping','rebooting','modifying','maintenance','upgrade-failed','storage-full','configuring-log-exports','configuring-iam-database-auth','inaccessible-encryption-credentials','incompatible-restore','deleting','Available','',undefined])
  await test('RDS start: an unexpected status fails at once: '+JSON.stringify(status),async()=>{const m=rdsStart(['starting',status,'available']);refused(await open(m),m,2)});
 for(const status of ['starting','configuring-enhanced-monitoring','backing-up','stopping'])
  await test('RDS start: a database found '+status+' before any start is not waited for',async()=>{const m=fixture({dbStatus:status});const r=await open(m);assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0);assert.equal(rdsPolls(m),0);assert.equal(mode(m),'off')});
 await test('RDS start: a refused start and a failed poll end the open with no capacity',async()=>{
  for(const[failAt,error,polls,started]of[['StartRds','Rds.InvalidDbInstanceStateException',0,0],['PollRds','Rds.RdsException',1,1]]){const m=rdsStart(['starting','available'],{failAt,error});refused(await open(m),m,polls,started)}
 });
 for(const[label,edit]of[
  ['the arming is withdrawn',m=>{m.store.get('mode').enabled.BOOL=false}],
  ['maintenance starts',m=>{m.store.set('maintenance',{pk:{S:'maintenance'}})}],
  ['the approval changes',m=>{m.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'}],
  ['the mode leaves off',m=>{m.store.get('mode').state.S='day-close'}],
  ['the lease is lost',m=>{m.store.get('lock#runtime').owner.S='FOREIGN'}],
  ['the execution is redriven',m=>{m.o.redrive=1}]])
  await test('RDS start: '+label+' during the wait: nothing is written after available',async()=>{
   let at;const m=rdsStart(['starting','configuring-enhanced-monitoring','backing-up','available'],{onPoll:async(n,m)=>{if(n===2){edit(m);at=m.writes.length}}});const r=await open(m);
   assert.equal(r.status,'FAIL',m.trace.join(','));assert.equal(rdsPolls(m),4);assert.ok(m.trace.includes('OpenMode'));assert.equal(capacity(m),0);assert.equal(starts(m),1);assert.notEqual(mode(m),'spot-active');
   assert.deepEqual(m.writes.slice(at).filter(x=>!x.operation.startsWith('ddb:')),[]);assert.ok(!m.writes.slice(at).some(x=>x.key==='mode'));
  });
 await test('RDS start: a second open during the wait takes no lease and writes nothing',async()=>{
  const m=rdsStart(['stopped','configuring-enhanced-monitoring','available'],{onPoll:async(n,m)=>{if(n!==1)return;const now=m.now,before=m.writes.length;m.inner=true;const r=await open(m,'manual-rds-second','second');m.inner=false;leaseBusy(r,m);assert.equal(m.writes.length,before);assert.equal(lease(m),'test');assert.ok(!m.store.has('run#day-open#manual-rds-second'));m.now=now}});
  opened(await open(m),m,3);
 });
 await test('RDS start: the same run key never starts the database twice',async()=>{const m=rdsStart([...observed,'available']);m.store.set('run#day-open#manual-rds-start',{pk:{S:'run#day-open#manual-rds-start'}});const r=await open(m);assert.equal(r.status,'FAIL');assert.equal(m.writes.length,0);assert.equal(rdsPolls(m),0)});
}
// 2026-12-08, the first real Spot interruption in production. The fixtures replay what each failed run observed, with fake IDs
// and times relative to the fixed clock: the address reading unassociated between the Spot and the On-Demand host
// (ReadOdPromotion, States.QueryEvaluationError), origin-guard's FencePrepare cancelled by a TransactionConflict with
// od-standby's Bootstrap for the same notice, a refresh of the interrupted holder failing (healthFailures=1), and origin-guard
// runs offered the interrupted holder back while the prepare ran (PromotionPolicy). Each also has the runs it must not hide.
// The duplicate prepare was not seen on 12-08 (FencePrepare failed first); it is what a retried FencePrepare starts.
export const withHook=(m,fn)=>{const before=m.o.midHook;m.o.midHook=async(s,x)=>{if(before)await before(s,x);await fn(s,x)};return m};
// The address read by `reader` is unassociated `gap` times, then shows what `after` sets.
export const addressGap=(m,reader,gap,after)=>withHook(m,async(s,x)=>{if(s!==reader||x.attempt)return;x.gapReads=(x.gapReads??0)+1;if(x.gapReads<=gap)x.o.holder='';else after(x)});
export const entered=(m,n)=>m.trace.filter(x=>x===n).length;
const ATTESTED=id=>({pk:{S:'ready#'+id},instanceId:{S:id},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(fixed-1000)},validUntil:{N:String(fixed+600000)}});
// Every EIP holder reader, the run that reaches it, the state its success goes on to, and its poll bound.
export const readers={
 PollPromotion:{name:'day-open',bound:8,next:'ReacquireSmoke',make:()=>fixture({childNoChange:true}),input:()=>({trigger:'manual',scheduledTime:'manual-open'}),after:x=>{x.o.holder=SPOT},done:r=>r.status==='PASS'},
 VerifyAddress:{name:'origin-guard',bound:6,next:'RecordPromotion',make:()=>{const md=fixture().store.get('mode');md.state.S='spot-active';return fixture({mode:md,desired:1,spots:[SPOT],ready:{[SPOT]:ATTESTED(SPOT)},eipNoChange:true})},input:()=>({trigger:'manual',scheduledTime:'manual-guard',intent:'promote-spot',target:SPOT}),after:x=>{x.o.holder=SPOT},done:r=>r.status==='PASS'},
 ReadOdPromotion:{name:'od-standby',bound:28,next:'ReacquireE2e',make:()=>raceFixture([readyResult()],{},{holder:raceSpot}),input:()=>prepareInput(),after:x=>{x.o.holder=OD;x.o.spotState='shutting-down';x.store.get('mode').state.S='od-active'},done:r=>r.status==='PASS'},
 ReadFailbackAddress:{name:'od-standby',bound:8,next:'ReacquireFailback',make:()=>failbackParent('Never').m,input:()=>failbackParentInput(),after:x=>{x.o.holder=SPOT},done:r=>r.status==='PASS'},
 // A failed failback end-to-end smoke restores the OD and still reports the failure (RestoreCooldown, then Failure).
 ReadRestoreAddress:{name:'od-standby',bound:8,next:'ReacquireRestore',make:()=>{const m=failbackParent('Never').m;m.o.commandFailAt=['FailbackE2e'];return m},input:()=>failbackParentInput(),after:x=>{x.o.holder=OD},done:(r,m)=>r.status==='FAIL'&&m.trace.includes('RestoreCooldown')}
};
export const readerRun=async(reader,gap,doc=readDoc(readers[reader].name))=>{const c=readers[reader],m=addressGap(c.make(),reader,gap,c.after);const r=await replay(doc,m,c.input(),4000,'reader');return {r,m}};
// origin-guard on the holder's Spot interruption notice; `conflicts` cancels that many attempts of a transaction.
export const guardNotice=(conflicts={},extra={})=>{const m=raceFixture([readyResult()],{},{conflicts:{...conflicts},...extra});return m};
export const noticeRun=m=>guardRun(m,guardSignal(m,'EC2 Spot Instance Interruption Warning'),'guard-notice');
export const preparesSent=(m,from=0)=>m.writes.slice(from).filter(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='prepare').length;
// A failover another prepare owns: failover-prep, with its start recorded at `startedAt` and its OD booting.
export const preparing=(m,startedAt=m.now-60000)=>{m.store.get('mode').state.S='failover-prep';m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(startedAt)},odDeadline:{N:String(startedAt+7200000)},starts:{N:'1'}});m.o.odState='running';m.o.odPublic=true;return m};
export const peerFixture=(startedAt)=>{const m=raceFixture([readyResult()],{},{holder:raceSpot});return preparing(m,startedAt===undefined?m.now-60000:startedAt)};
export const guardPrepare=()=>guardPrepareAt('guard');
// The second prepare passes PrepareGate before the first moves the mode, and loses at FailoverMode after its Bootstrap.
export const lateDuplicate=(edit=x=>preparing(x,x.now))=>{const m=raceFixture([readyResult()],{},{holder:raceSpot});return withHook(m,async(s,x)=>{if(s==='Bootstrap'&&!x.attempt&&!x.moved){x.moved=true;edit(x)}})};
export const interruptedSpot=(m,{at=m.now-25000,field='interruptionAt',healthFailures=0}={})=>{m.store.set('instance#'+raceSpot,{pk:{S:'instance#'+raceSpot},firstInServiceAt:{N:String(fixed-3600000)},asg:{S:vars.asg_name},healthFailures:{N:String(healthFailures)},[field]:{N:String(at)}});return m};
export const odStateEvent=(m,state='running')=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-od-'+state,source:'aws.ec2','detail-type':'EC2 Instance State-change Notification',detail:{'instance-id':OD,state}}});
export const guardHealth=()=>({trigger:'manual',scheduledTime:'manual-guard-RefreshHolder',action:'supervise',reason:'guard-health'});
// A refresh of the Spot holder whose smoke fails.
export const failingRefresh=(notice={})=>{const m=raceFixture([readyResult()],{},{holder:raceSpot,commandFailAt:['RefreshSpotSmoke']});return notice===null?m:interruptedSpot(m,notice)};
// 2026-12-10 12:05 (#152): the holder-loss prepare moves the mode to failover-prep after this refresh read it, and releases its
// lease for the boot wait, and the refresh takes the lease 17 s after the notice. Since P3-c9 its smoke is refused at the fence,
// on the mode alone. A mode moved after that fence (at 'RefreshSpotSmoke') is refused at RecordHealthFailure, as on 12-10.
export const supersededRefresh=(notice={at:fixed-17000},move=x=>preparing(x,x.now),at='Bootstrap')=>withHook(failingRefresh(notice),async(s,x)=>{if(s===at&&!x.moved){x.moved=true;move(x)}});
export const REFRESH_REFUSALS={
 FenceRefreshSpotSmoke:{at:'Bootstrap',classify:'ClassifyRefreshFence',reasons:['None','ConditionalCheckFailed','None'],conflict:['None','TransactionConflict','None'],other:['None','ConditionalCheckFailed','None','None']},
 RecordHealthFailure:{at:'RefreshSpotSmoke',classify:'ClassifyRefreshConflict',reasons:['None','ConditionalCheckFailed','None','None'],conflict:['None','TransactionConflict','None','None'],other:['None','ConditionalCheckFailed','None']}};
const noWrites=(m,from=0)=>assert.deepEqual(m.writes.slice(from),[]);
const ended=(r,m,state)=>assert.equal(r.status==='PASS'&&m.trace.at(-1)===state,true,m.trace.slice(-5).join(','));

// #263: the morning (07:15 on a weekday, mode off, the address on the stopped On-Demand host) in which the Spot host is in service
// and its check does not pass. `check` is the answer of every poll, or a script of answers.
export const MORNING=Date.parse('2026-10-21T22:15:00.000Z'),morningDay='day#2026-10-22',opensAt=t=>Date.parse('2026-10-22T'+t+'+09:00');
export const morning=(check,extra={})=>{const md=fixture().store.get('mode');Object.assign(md,{state:{S:'off'},scope:{S:'production'}});delete md.armedUntil;
 return fixture({now:MORNING,mode:md,dbStatus:'stopped',childNoChange:true,...(check?{invocations:{SpotSmokeRead:[check].flat(),OdReadinessRead:[notReady(),readyResult()],OdEndToEndRead:[readyResult()]}}:{}),...extra})};
export const checkEnds=(Status,ResponseCode=-1)=>({Status,ResponseCode});
export const openRun=(m,doc=readDoc('day-open'),execution='open')=>replay(doc,m,{trigger:'scheduler',scheduledTime:new Date(MORNING).toISOString()},1500,execution);
export const withoutCheckBranch=()=>{const d=readDoc('day-open');const c=d.States.SpotSmokeChoice;assert.deepEqual([c.Choices.length,c.Default],[3,'FenceOpenMissed']);c.Choices.pop();c.Default='Failure';return d};
// The prepare day-open asks for runs beside it, from the moment of the request: here before the 07:55 reads, on its own clock.
export const besideOpen=(m,after)=>{let asked;return withHook(m,async(s,x)=>{if(s==='OpenMissed')asked=x.now;if(s==='RefreshSnapshot'&&asked){const keep=x.now,at=asked;asked=0;x.now=at+5000;
 const input=JSON.parse(x.writes.filter(w=>w.operation==='startExecution').at(-1).args.Input);x.child=await replay(readDoc('od-standby'),x,input,3000,'prepare');x.childEnd=x.now;if(after)await after(x);x.now=Math.max(keep,x.now)}
 if(s==='ReadOdPromotion'){x.promoted=await guardPromote(x)}})};
async function failedCheckTests(test){
 const mode=m=>m.store.get('mode').state.S,failedCheck=checkEnds('Failed',1),odStarts=m=>m.writes.filter(x=>x.operation==='startInstances').length;
 // The run ends as failed and alerts, asks for nothing, and leaves the mode and a free lease.
 const stopped=(r,m)=>{assert.equal(r.status,'FAIL',m.trace.slice(-5).join(','));assert.deepEqual([preparesSent(m),mode(m),m.o.odState,m.store.has('lock#runtime'),m.store.has('ready#'+SPOT)],[0,'spot-active','stopped',false,false])};
 // One request, from a Spot that never got the address or a ready#.
 const asked=(r,m)=>{assert.equal(r.status,'FAIL','the morning still alerts');assert.equal(preparesSent(m),1,m.trace.slice(-5).join(','));assert.ok(!m.trace.includes('AttestSpot')&&!m.trace.includes('PromoteSpot')&&!m.store.has('ready#'+SPOT));assert.equal(m.o.holder,OD)};

 await test('#263 a failed check opens the day on the On-Demand host at once, and the 08:00 check passes (before: closed all day)',async()=>{
  const before=morning(failedCheck);stopped(await openRun(before,withoutCheckBranch()),before);
  const m=besideOpen(morning(failedCheck)),r=await openRun(m);if(m.hookError)throw m.hookError;assert.equal(m.child.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.promoted.status,'PASS');assert.ok(!m.trace.includes('AttestSpot')&&!m.trace.includes('PromoteSpot'));
  assert.deepEqual([mode(m),m.o.holder,m.o.odState,m.store.get(morningDay).starts.N,odStarts(m),preparesSent(m),m.store.has('lock#runtime')],['od-active',OD,'running','1',1,1,false]);assert.ok(m.childEnd<opensAt('07:50'),'open before 07:50');
  assert.equal(r.status,'FAIL','day-open still ends as failed, as for a missing Spot: the alert stays');assert.ok(m.trace.includes('MorningOdAttestation'));
  m.now=opensAt('08:00');const from=m.writes.length,ready=await replay(readDoc('ready-check'),m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()});assert.equal(ready.status,'PASS',m.trace.slice(-3).join(','));noWrites(m,from)});
 await test('#263 the evening after it: day-close ends in off with both hosts stopped',async()=>{const m=besideOpen(morning(failedCheck,{spotEnds:true}));await openRun(m);assert.equal(mode(m),'od-active');
  m.now=opensAt('22:00');closing(m,async(s,x)=>{if(s==='ReadNightRds')x.o.dbStatus='stopped';if(s==='WaitPark'||s==='ReadPark')x.o.holder=OD});const r=await runClose(m);assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.deepEqual([mode(m),m.o.odState,m.o.odPublic,m.o.desired,m.o.holder,m.store.has('lock#runtime')],['off','stopped',false,0,OD,false])});

 for(const[label,check,polls]of [['failed',failedCheck,1],['timed out',checkEnds('TimedOut'),1],['Success with another code, which is no pass',checkEnds('Success',1),1],['timed out after a while',[...Array(29).fill(checkEnds('InProgress')),checkEnds('TimedOut')],30],...['Pending','InProgress','Delayed'].map(x=>['still '+x+' when the polls are spent',checkEnds(x),36])])
  await test('#263 the check '+label+': one request',async()=>{const m=morning(check);asked(await openRun(m),m);assert.equal(sent(m,'SpotSmokeRead'),polls);assert.equal(sent(m,'SpotSmoke'),1,'the check is not sent again')});
 for(const[label,check]of [['cancelled',checkEnds('Cancelled')],['being cancelled',checkEnds('Cancelling')],['a status not known',checkEnds('Undeliverable')],['no status',{}]])
  await test('#263 the check ends in '+label+': no request, as before',async()=>{const m=morning(check),old=morning(check);stopped(await openRun(m),m);stopped(await openRun(old,withoutCheckBranch()),old);assert.deepEqual(m.trace,old.trace)});
 for(const[state,error]of [['SpotSmoke','Ssm.AccessDeniedException'],['SpotSmoke','Ssm.InvalidInstanceIdException'],['SpotSmoke','States.Timeout'],['SpotSmokeRead','Ssm.AccessDeniedException'],['SpotSmokeRead','Ssm.InvocationDoesNotExistException'],['SpotSmokeRead','States.Timeout']])
  await test('#263 '+state+' ends in '+error+': the state of the host is not known, no request, as before',async()=>{const m=morning(failedCheck,{failAt:state,error});stopped(await openRun(m),m);assert.equal(sent(m,'FenceOpenMissed'),0)});

 for(const[label,make,runs]of [['a normal morning',()=>morning(readyResult(),{childNoChange:false}),'PASS'],['no Spot capacity',()=>morning(null,{spotNeverReady:true,childPrepareOd:true}),'FAIL'],['a check that passes after 07:50',()=>morning([...Array(3).fill(checkEnds('InProgress')),readyResult()],{midHook:async(s,x)=>{if(s==='SpotSmoke')x.now=opensAt('07:49:45')}}),'FAIL']])
  await test('#263 '+label+' is the same run as before',async()=>{const m=make(),old=make();assert.equal((await openRun(m)).status,runs,m.trace.slice(-5).join(','));assert.equal((await openRun(old,withoutCheckBranch())).status,runs);
   assert.deepEqual(m.trace,old.trace);assert.deepEqual(m.writes.map(x=>[x.operation,x.key??x.args]),old.writes.map(x=>[x.operation,x.key??x.args]))});

 // Between the end of the check and the request.
 const at=(fn,extra)=>{const m=morning(failedCheck,extra);let done=false;return withHook(m,async(s,x)=>{if(s==='FenceOpenMissed'&&!done){done=true;await fn(x)}})};
 for(const[label,fn]of [['maintenance is set',x=>x.store.set('maintenance',{pk:{S:'maintenance'}})],['the workflows are disarmed',x=>{x.store.get('mode').enabled.BOOL=false}],['an operator moved the mode',x=>{x.store.get('mode').state.S='failover-prep'}],['day-close took the mode',x=>{x.store.get('mode').state.S='day-close'}],['another run has the lease',x=>foreignLease(x,3600000)]])
  await test('#263 '+label+' during the check: the fence refuses the request',async()=>{const m=at(fn),r=await openRun(m);assert.equal(r.status,'FAIL');assert.deepEqual([preparesSent(m),sent(m,'OpenMissed'),m.o.odState],[0,0,'stopped'])});
 await test('#263 a transaction conflict at the fence is tried again: one request',async()=>{const m=morning(failedCheck,{conflicts:{FenceOpenMissed:1}});asked(await openRun(m),m)});
 await test('#263 a second day-open during the check writes nothing, and the first one asks once',async()=>{let second;const m=morning([checkEnds('InProgress'),failedCheck]);let done=false;
  withHook(m,async(s,x)=>{if(s==='SpotSmokeRead'&&!done){done=true;const keep=x.now,from=x.writes.length,trace=x.trace.length;second=await openRun(x,undefined,'second');second.writes=x.writes.length-from;second.trace=x.trace.slice(trace);x.now=keep}});
  const r=await openRun(m);assert.deepEqual([second.status,second.writes,second.trace.includes('Bootstrap')],['FAIL',0,false]);asked(r,m)});
 await test('#263 three starts already that day: od-standby refuses the request, and no host starts',async()=>{const m=besideOpen(morning(failedCheck));m.store.set(morningDay,{pk:{S:morningDay},starts:{N:'3'}});await openRun(m);assert.equal(m.child.status,'FAIL');assert.deepEqual([odStarts(m),m.store.get(morningDay).starts.N,mode(m)],[0,'3','spot-active'])});
 await test('#263 the On-Demand host does not become ready: degraded with one start and a free lease, exactly as on a morning without Spot',async()=>{
  const broken={OdReadinessRead:[notReady(),hostFailure()]},left=async m=>{besideOpen(m);const r=await openRun(m);assert.deepEqual([r.status,m.child.status],['FAIL','FAIL']);return [mode(m),m.o.holder,m.o.odState,m.store.get(morningDay).starts.N,odStarts(m),preparesSent(m),m.store.has('lock#runtime'),m.store.has('ready#'+OD)]};
  const check=morning(failedCheck);check.o.invocations.OdReadinessRead=broken.OdReadinessRead;const none=morning(null,{spotNeverReady:true,invocations:structuredClone(broken)});
  const a=await left(check),b=await left(none);assert.deepEqual(a,['degraded',OD,'running','1',1,1,false,false]);assert.deepEqual(a,b)});

 // The Spot is interrupted while its check runs. It holds no address, so its events never ask: the end of the check does.
 await test('#263 an interruption during the check: its event writes nothing under the lease, the check times out, one request and one start',async()=>{let event,done=false;
  const m=besideOpen(morning([checkEnds('InProgress'),checkEnds('TimedOut')]),async x=>{Object.assign(x.o,{spotLifecycle:'Terminating:Wait',spotState:'terminated'});const from=x.writes.length;x.hook=await hookRun(x,undefined,SPOT);x.hookWrites=x.writes.slice(from)});
  withHook(m,async(s,x)=>{if(s==='SpotSmokeRead'&&!done){done=true;const keep=x.now,from=x.writes.length;event=await guardRun(x,guardSignal(x,'EC2 Spot Instance Interruption Warning',SPOT),'notice');event.writes=x.writes.length-from;x.now=keep}});
  await openRun(m);if(m.hookError)throw m.hookError;assert.equal(event.writes,0);assert.equal(m.child.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.hook.status,'PASS');assert.ok(m.hookWrites.every(x=>x.operation.startsWith('ddb:')),'the terminate hook only records');
  assert.deepEqual([mode(m),m.o.holder,preparesSent(m),odStarts(m),m.store.get(morningDay).starts.N],['od-active',OD,1,1,'1'])});
}

// #252, 2026-12-25 14:44:41: the Spot host was ended without a warning. Its terminate hook is delivered about two minutes
// later, when the host is terminated, no task runs and no instance holds the address any more, still in spot-active.
export const terminateHook=(m,id=raceSpot)=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-terminate-'+id,source:'aws.autoscaling','detail-type':'EC2 Instance-terminate Lifecycle Action',detail:{AutoScalingGroupName:vars.asg_name,EC2InstanceId:id}}});
export const endedSpot=(extra={},hooks={},at='2026-10-21T05:44:41.000Z')=>raceFixture([notReady(),readyResult()],hooks,{now:Date.parse(at),holder:'',spotLifecycle:'Terminating:Wait',spotState:'terminated',spotLaunchAt:Date.parse(at)-3600000,service:{desired:1,running:0},...extra});
export const hookRun=(m,doc=readDoc('origin-guard'),id=raceSpot)=>replay(doc,m,terminateHook(m,id),1500,'guard-hook');
async function unannouncedEndTests(test){
 const dayKey='day#2026-10-21',NEXT_SPOT='i-0000000000000000b';
 const mode=m=>m.store.get('mode').state.S,inMode=state=>{const x=endedSpot();x.store.get('mode').state.S=state;return x};
 const standby=(m,input,label)=>replay(readDoc('od-standby'),m,input,3000,label);
 const recordedOnly=(r,m,id=raceSpot)=>{assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.ok(m.trace.includes('SignalDispatch')&&!m.trace.includes('FencePrepare'),m.trace.slice(-5).join(','));
  assert.ok(m.store.get('instance#'+id).terminatingAt);assert.ok(!m.writes.some(x=>!x.operation.startsWith('ddb:')),'no request, no start and no address change');assert.ok(!m.store.has('lock#runtime'))};
 const failedOver=(r,m)=>{assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.deepEqual([mode(m),m.o.holder,m.store.get(dayKey).starts.N,m.store.has('lock#runtime')],['od-active',OD,'1',false]);assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1)};
 const promotes={ReadOdPromotion:async x=>{assert.equal((await guardPromote(x)).status,'PASS')}};

 await test('#252 replay of 12-25 14:44:41: the terminate hook asks for one prepare at once, and that prepare fails over (before: only the record, and the 15:00 tick asked)',async()=>{
  const old=readDoc('origin-guard');assert.equal(old.States.SignalDispatch.Choices.length,2);old.States.SignalDispatch.Choices.pop();const before=endedSpot();recordedOnly(await hookRun(before,old),before);
  const m=endedSpot({},promotes),r=await hookRun(m);assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(preparesSent(m),1);assert.ok(m.store.get('instance#'+raceSpot).terminatingAt);
  assert.deepEqual([mode(m),m.o.odState,m.store.has('lock#runtime')],['spot-active','stopped',false],'the guard itself only asks');assert.ok(m.now-Date.parse('2026-10-21T05:44:41.000Z')<60000,'no wait before the request');
  const input=JSON.parse(m.writes.find(x=>x.operation==='startExecution').args.Input);assert.deepEqual([input.action,input.reason],['prepare','guard-signal']);
  const child=await standby(m,input,'prepare');if(m.hookError)throw m.hookError;failedOver(child,m);
  const from=m.writes.length,trace=m.trace.length;await guardRun(m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()},'tick');assert.equal(preparesSent(m,from),0,'the next tick asks for nothing: '+m.trace.slice(trace).slice(-4).join(','));assert.equal(m.store.get(dayKey).starts.N,'1')});

 await test('#252 a warning already started the switch: the hook of the ended host during its boot wait only records, and the host starts once',async()=>{let hook;
  const m=raceFixture([notReady(),readyResult()],{PollBoot:async x=>{Object.assign(x.o,{holder:'',spotLifecycle:'Terminating:Wait',spotState:'terminated'});assert.equal(x.store.get('mode').state.S,'failover-prep');const from=x.trace.length;hook=await hookRun(x);hook.trace=x.trace.slice(from)},...promotes},{holder:raceSpot});
  const r=await standby(m,guardSignal(m,'EC2 Spot Instance Interruption Warning'),'event');if(m.hookError)throw m.hookError;
  assert.equal(hook.status,'PASS');assert.ok(hook.trace.includes('SignalDispatch')&&!hook.trace.includes('FencePrepare'),hook.trace.slice(-5).join(','));assert.equal(preparesSent(m),0);failedOver(r,m)});
 await test('#252 the switch starts between the hook run\'s reads and its request: the prepare it asks for ends as the peer\'s, with no write and no second start',async()=>{
  const m=endedSpot();withHook(m,async(s,x)=>{if(s==='Bootstrap'&&!x.moved){x.moved=true;preparing(x,x.now)}});const r=await hookRun(m);assert.equal(r.status,'PASS');assert.equal(preparesSent(m),1);
  const input=JSON.parse(m.writes.find(x=>x.operation==='startExecution').args.Input),from=m.writes.length,child=await standby(m,input,'prepare');assert.equal(child.status,'PASS');assert.equal(m.trace.at(-1),'PrepareOwnedByPeer');assert.deepEqual(m.writes.slice(from),[]);assert.equal(m.store.get(dayKey).starts.N,'1')});
 for(const state of ['failover-prep','od-active','failback','degraded','off'])await test('#252 the hook with the address unheld in '+state+' only records',async()=>{const m=inMode(state);recordedOnly(await hookRun(m),m);assert.equal(mode(m),state)});

 await test('#252 day-close: its scale-in ends the host with the address unheld, and the hook ends at Done with no lease and no write',async()=>{const m=inMode('day-close');foreignLease(m,3600000);const r=await hookRun(m);assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'Done');assert.ok(!m.trace.includes('BootstrapGate'));assert.deepEqual(m.writes,[])});
 for(const[label,at]of [['at 21:40, before day-close','2026-10-21T12:40:00.000Z'],['at 22:00, before day-close moves the mode','2026-10-21T13:00:01.000Z'],['at 06:59','2026-10-20T21:59:59.000Z'],['on a Saturday','2026-10-24T05:44:41.000Z']])
  await test('#252 '+label+' the hook only records',async()=>{const m=endedSpot({},{},at);recordedOnly(await hookRun(m),m)});
 await test('#252 at 21:39 the hook still asks',async()=>{const m=endedSpot({},{},'2026-10-21T12:39:00.000Z');assert.equal((await hookRun(m)).status,'PASS');assert.equal(preparesSent(m),1)});

 await test('#252 a replaced host: the hook of the old host, with the new one holding the address, only records',async()=>{const m=raceFixture([readyResult()],{},{holder:NEXT_SPOT,spots:[raceSpot,NEXT_SPOT],desired:1});recordedOnly(await hookRun(m),m);assert.equal(m.o.holder,NEXT_SPOT)});
 await test('#252 the hook of the host that still holds the address asks as before',async()=>{for(const state of ['spot-active','degraded']){const m=raceFixture([readyResult()],{},{});m.store.get('mode').state.S=state;assert.equal((await hookRun(m)).status,'PASS');assert.equal(preparesSent(m),1,state)}});

 await test('#252 the three starts of the day are spent: the hook only records, and no prepare is refused with an alert',async()=>{for(const[starts,asked]of [['0',1],['2',1],['3',0],['4',0]]){const m=endedSpot({day:{pk:{S:dayKey},starts:{N:starts}}}),r=await hookRun(m);assert.equal(r.status,'PASS');assert.equal(preparesSent(m),asked,starts);if(!asked)recordedOnly(r,m)}});
 await test('#252 the On-Demand host is not stopped yet: the hook only records',async()=>{for(const odState of ['stopping','pending','running']){const m=endedSpot({odState});recordedOnly(await hookRun(m),m)}});
 await test('#252 a warning or a rebalance recommendation with the address unheld only records',async()=>{for(const type of ['EC2 Spot Instance Interruption Warning','EC2 Instance Rebalance Recommendation']){const m=endedSpot(),r=await guardRun(m,guardSignal(m,type));assert.equal(r.status,'PASS');assert.equal(preparesSent(m),0,type)}});
 await test('#252 static: the branch comes after the one it adds to, and has the limits od-standby sets for a prepare',()=>{const d=readDoc('origin-guard').States.SignalDispatch,gate=readDoc('od-standby').States.PrepareGate.Choices.find(x=>x.Next==='PreparePath').Condition.replaceAll('$day.','$tickDay.');
  assert.equal(d.Choices[0].Condition,"{% $signalTarget=$holder and $signalField in ['interruptionAt','terminatingAt'] and $mode.state.S in ['spot-active','degraded'] %}");assert.deepEqual([d.Choices.map(x=>x.Next),d.Default],[['FencePrepare','FencePrepare'],'Release']);
  const c=d.Choices[1].Condition,limits=c.slice(c.indexOf('$instances['),-3);assert.ok(limits.startsWith('$instances[')&&limits.includes("'21:40'")&&gate.includes(limits),limits)});
}

async function interruptionTests(test){
 // 1. The EIP holder readers.
 await test('12-08 readers: no EIP holder read can fail on an unassociated address',async()=>{const guard="$exists($states.result.Addresses[0].InstanceId) ? $states.result.Addresses[0].InstanceId : ''";let reads=0;
  for(const name of names)walk(readDoc(name),x=>{if(!x.includes('Addresses[0].InstanceId'))return;reads++;assert.ok(!x.split(guard).join('').includes('Addresses[0].InstanceId'),name+': '+x)});assert.ok(reads>=8,String(reads))});
 for(const[reader,c]of Object.entries(readers)){
  await test('12-08 readers: '+reader+' polls an unassociated address and goes on once it moves',async()=>{const{r,m}=await readerRun(reader,2);assert.equal(c.done(r,m),true,r.status+' '+m.trace.slice(-6).join(','));assert.equal(entered(m,reader),3);assert.ok(m.trace.includes(c.next))});
  await test('12-08 readers: '+reader+' never associated ends Failed inside its bound',async()=>{const{r,m}=await readerRun(reader,Infinity);assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes(c.next));assert.ok(entered(m,reader)>1&&entered(m,reader)<=c.bound,String(entered(m,reader)))});
  await test('12-08 readers: '+reader+' failing is a Task failure, not an unassociated address',async()=>{const m=addressGap(c.make(),reader,0,c.after);m.o.failAt=reader;m.o.error='Ec2.UnauthorizedOperation';const r=await replay(readDoc(c.name),m,c.input(),4000);assert.equal(r.status,'FAIL');assert.equal(entered(m,reader),1);assert.equal(m.calls.filter(x=>x.state===reader).length,3);assert.ok(!m.trace.includes(c.next))});
 }
 await test('12-08 replay: ReadOdPromotion reading unassociated for 52 s still promotes the OD',async()=>{const{r,m}=await readerRun('ReadOdPromotion',3);assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));assert.equal(entered(m,'ReadRecoveryMode'),3);assert.equal(m.o.holder,OD);assert.ok(m.calls.some(x=>x.state==='OdEndToEnd'));assert.equal(m.store.has('lock#runtime'),false)});

 // 2. A cancelled transaction is retried twice, re-evaluating every condition; nothing else is retried.
 await test('transactions: every transaction of day-open, origin-guard and od-standby retries only a cancellation, twice; day-close and every other write do not retry',async()=>{
  const want=[{ErrorEquals:['DynamoDb.TransactionCanceledException'],IntervalSeconds:1,MaxAttempts:2,BackoffRate:2,JitterStrategy:'FULL'}];let txns=0;
  for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States)){if(st.Type!=='Task')continue;const op=st.Resource.split(':').at(-1),read=/^(get|describe|list|batchGet)/i.test(op);
   if(op==='transactWriteItems'){txns++;if(name==='day-close')assert.equal(st.Retry,undefined,n);else assert.deepEqual(st.Retry,want,name+'/'+n)}else if(!read)assert.equal(st.Retry,undefined,'external write '+name+'/'+n)}assert.ok(txns>100)});
 for(const n of [1,2])await test('12-08 replay: origin-guard FencePrepare cancelled by a TransactionConflict '+n+'x still asks od-standby to prepare',async()=>{const m=guardNotice({FencePrepare:n});const r=await noticeRun(m);
  assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.calls.filter(x=>x.state==='FencePrepare').length,n+1);assert.equal(preparesSent(m),1);assert.ok(m.store.get('instance#'+raceSpot).interruptionAt);assert.equal(m.store.has('lock#runtime'),false)});
 await test('transactions: three cancellations keep the Failure path, with no prepare and the lease released',async()=>{const m=guardNotice({FencePrepare:3});const r=await noticeRun(m);
  assert.equal(r.status,'FAIL');assert.equal(m.calls.filter(x=>x.state==='FencePrepare').length,3);assert.equal(preparesSent(m),0);assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(m.store.has('lock#runtime'),false)});
 await test('transactions: a ConditionalCheckFailed is refused again on every attempt and never treated as success',async()=>{const m=withHook(guardNotice(),async(s,x)=>{if(s==='FencePrepare'&&!x.attempt)foreignLease(x,600000)});const r=await noticeRun(m);
  assert.equal(r.status,'FAIL');assert.equal(m.calls.filter(x=>x.state==='FencePrepare').length,3);assert.equal(preparesSent(m),0);assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard')});
 await test('transactions: a retry evaluates the arming and the lease again (disarmed between attempts: no prepare)',async()=>{const m=withHook(guardNotice({FencePrepare:1}),async(s,x)=>{if(s==='FencePrepare'&&x.attempt===1)x.store.get('mode').enabled.BOOL=false});const r=await noticeRun(m);
  assert.equal(r.status,'FAIL');assert.equal(preparesSent(m),0)});
 await test('transactions: a timeout, whose outcome is unknown, is not retried',async()=>{const m=guardNotice({},{failAt:'FencePrepare',error:'States.Timeout'});const r=await noticeRun(m);assert.equal(r.status,'FAIL');assert.equal(m.calls.filter(x=>x.state==='FencePrepare').length,1);assert.equal(preparesSent(m),0)});
 await test('transactions: a Bootstrap cancelled once takes the lease on its retry, with no 20 s lease wait',async()=>{const m=addressGap(raceFixture([readyResult()],{},{holder:raceSpot,conflicts:{Bootstrap:1}}),'ReadOdPromotion',0,readers.ReadOdPromotion.after);const r=await replay(readDoc('od-standby'),m,prepareInput(),3000);
  assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.ok(!m.trace.includes('BootstrapBusy'));assert.equal(m.calls.filter(x=>x.state==='Bootstrap').length,2)});

 // 3a. A second prepare of a failover another prepare owns.
 await test('peer prepare: the guard-signal prepare a retried FencePrepare now starts, after the event prepare moved the mode, ends prepare-owned-by-peer with no write',async()=>{const m=peerFixture();const r=await replay(readDoc('od-standby'),m,guardPrepare(),1500);ended(r,m,'PrepareOwnedByPeer');noWrites(m);assert.equal(m.store.has('lock#runtime'),false)});
 await test('peer prepare: a redelivered holder-loss notice ends prepare-owned-by-peer with no write',async()=>{const m=peerFixture();const r=await replay(readDoc('od-standby'),m,guardSignal(m,'EC2 Spot Instance Interruption Warning'),1500);ended(r,m,'PrepareOwnedByPeer');noWrites(m)});
 await test('peer prepare: losing at FailoverMode after its Bootstrap releases the lease and ends prepare-owned-by-peer',async()=>{const m=lateDuplicate();const r=await replay(readDoc('od-standby'),m,guardPrepare(),1500);ended(r,m,'PrepareOwnedByPeer');
  assert.equal(m.calls.filter(x=>x.state==='FailoverMode').length,3);assert.ok(m.trace.includes('ReleasePeerPrepare'));assert.deepEqual(awsWrites(m),[]);assert.equal(m.store.has('lock#runtime'),false);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(m.store.get('day#2026-10-21').starts.N,'1')});
 for(const[label,make,input]of[
  ['no start recorded today',()=>{const m=peerFixture();m.store.delete('day#2026-10-21');return m},guardPrepare],
  ['a start older than the orphan window',()=>peerFixture(fixed-QUIESCE-1),guardPrepare],
  ['an event the rule cannot deliver',()=>peerFixture(),()=>({trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-forged',source:'aws.evil','detail-type':'EC2 Spot Instance Interruption Warning',detail:{'instance-id':raceSpot}}})]])
  await test('peer prepare: '+label+' keeps Failed with no write',async()=>{const m=make();const r=await replay(readDoc('od-standby'),m,input(),1500);assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes('PrepareOwnedByPeer'));noWrites(m)});
 for(const[label,edit,released]of[
  ['the mode moved on to od-active',x=>{preparing(x,x.now);x.store.get('mode').state.S='od-active'},true],
  // Release is bound to the arming it was taken under, so a changed approval leaves the lease to its expiry, as before.
  ['the approval changed',x=>{preparing(x,x.now);x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'},false],
  ['no start was recorded',x=>{x.store.get('mode').state.S='failover-prep'},true]])
  await test('peer prepare: after its Bootstrap, '+label+': the refusal keeps the Failure path'+(released?' and releases':''),async()=>{const m=withHook(raceFixture([readyResult()],{},{holder:raceSpot}),async(s,x)=>{if(s==='FailoverMode'&&!x.attempt&&!x.moved){x.moved=true;edit(x)}});const r=await replay(readDoc('od-standby'),m,guardPrepare(),1500);
   assert.equal(r.status,'FAIL');assert.ok(m.trace.includes('PeerPrepareChoice')&&!m.trace.includes('PrepareOwnedByPeer'),m.trace.slice(-6).join(','));assert.deepEqual(awsWrites(m),[]);assert.equal(m.store.has('lock#runtime'),!released)});
 await test('peer prepare: a lease lost before the release ends Failed and leaves the other lease',async()=>{const m=withHook(lateDuplicate(),async(s,x)=>{if(s==='ReleasePeerPrepare'&&!x.attempt)foreignLease(x,600000)});const r=await replay(readDoc('od-standby'),m,guardPrepare(),1500);
  assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes('PrepareOwnedByPeer'));assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard')});

 // 3b. origin-guard runs while a prepare replaces an interrupted Spot holder.
 await test('12-08 replay: the OD pending and running notices during the prepare end prepare-owns-failover with no lease and no write',async()=>{for(const state of ['pending','running']){const m=interruptedSpot(peerFixture(fixed-2000));const r=await guardRun(m,odStateEvent(m,state),'od-'+state);ended(r,m,'PrepareOwnsFailover');noWrites(m)}});
 await test('prepare owns failover: an ASG terminate hook on the holder counts as its notice',async()=>{const m=interruptedSpot(peerFixture(fixed-2000),{field:'terminatingAt'});const r=await guardRun(m,reconcile(m,'tick'),'tick');ended(r,m,'PrepareOwnsFailover');noWrites(m)});
 for(const[label,make,expect]of[
  ['a holder without a notice is recovered as before',()=>peerFixture(fixed-2000),'RecoverObserved'],
  ['a start past the orphan window goes to orphan cleanup',()=>interruptedSpot(peerFixture(fixed-QUIESCE)),'BootstrapOrphan'],
  ['spot-active is not a prepare',()=>{const m=interruptedSpot(peerFixture(fixed-2000));m.store.get('mode').state.S='spot-active';return m},null]])
  await test('prepare owns failover: '+label,async()=>{const m=make();await guardRun(m,odStateEvent(m),'od-event');assert.ok(!m.trace.includes('PrepareOwnsFailover'));if(expect)assert.ok(m.trace.includes(expect),m.trace.slice(-6).join(','))});

 // 3b-2. 2026-12-21 (N1): od-standby's event run moved the mode to failover-prep on the holder's interruption notice while
 // origin-guard's run for the same notice waited 21 s for the lease before RecordSignal. The ECS stop and the OD pending and
 // running notices in between found failover-prep with no notice on the holder, missed PrepareOwnsFailover and failed at
 // PromotionPolicy, refused only by the expired ready and the rebalanceAt of that day. With a valid ready and no rebalanceAt
 // (H1) such a run took the lease in the boot wait, moved the mode back to spot-active and stopped the prepared OD. The event
 // run now records the notice itself, before it moves the mode.
 const lossEvent=m=>guardSignal(m,'EC2 Spot Instance Interruption Warning');
 const holderTerminate=m=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-terminate',source:'aws.autoscaling','detail-type':'EC2 Instance-terminate Lifecycle Action',detail:{AutoScalingGroupName:vars.asg_name,EC2InstanceId:raceSpot}}});
 const ecsStopped=m=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-ecs-stopped',source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}}});
 const schedulerTick=m=>({trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()});
 const holderRecord=m=>m.store.get('instance#'+raceSpot)??{};
 const holderWrites=m=>m.writes.filter(x=>x.key==='instance#'+raceSpot);
 // A prepare with origin-guard runs before the parent's call of `at`, and the promote-od child once the Spot is going away.
 const lossPrepare=async({at='PollBoot',runs=[],edit=()=>{},input=lossEvent}={})=>{const seen=[];
  const m=raceFixture([notReady(),readyResult()],{[at]:async x=>{for(const[k,make]of runs){const from=x.trace.length,w=x.writes.length;const r=await guardRun(x,make(x),'guard-'+k);seen.push({k,status:r.status,trace:x.trace.slice(from),writes:x.writes.slice(w)})}},
   ReadOdPromotion:async x=>{x.o.spotState='shutting-down';assert.equal((await guardPromote(x)).status,'PASS')}},{holder:raceSpot});
  edit(m);const r=await replay(readDoc('od-standby'),m,input(m),3000,'event');if(m.hookError)throw m.hookError;return {r,m,seen}};
 const failedOver=(r,m)=>{assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,OD);assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1);assert.equal(m.store.get('day#2026-10-21').starts.N,'1');assert.equal(m.store.has('lock#runtime'),false)};
 const owned=s=>{assert.equal(s.status==='PASS'&&s.trace.at(-1)==='PrepareOwnsFailover',true,s.k+' '+s.trace.slice(-4).join(','));assert.deepEqual(s.writes,[],s.k)};
 const odNotices=[['ecs-stopped',ecsStopped],['od-pending',x=>odStateEvent(x,'pending')],['od-running',x=>odStateEvent(x,'running')]];
 await test('12-21 replay: the ECS stop and the OD pending and running notices in the boot wait end prepare-owns-failover, and the late notice run only records',async()=>{
  const{r,m,seen}=await lossPrepare({runs:[...odNotices,['notice',lossEvent]],edit:x=>{x.store.get('ready#'+raceSpot).validUntil.N=String(x.now-1);x.store.set('instance#'+raceSpot,{...holderRecord(x),pk:{S:'instance#'+raceSpot},rebalanceAt:{N:String(x.now-400)}})}});
  seen.slice(0,3).forEach(owned);const late=seen[3];assert.equal(late.status,'PASS');assert.ok(late.trace.includes('RecordSignal')&&!late.trace.includes('FencePrepare'),late.trace.slice(-5).join(','));
  assert.equal(preparesSent(m),0);failedOver(r,m)});
 for(const at of ['PollBoot','ReadSsmOnline'])await test('12-21 H1: with a valid ready and no rebalanceAt, origin-guard runs at '+at+' cannot move the prepare back to spot-active or stop its OD',async()=>{
  const{r,m,seen}=await lossPrepare({at,runs:[...odNotices,['tick',schedulerTick],['reconcile',x=>reconcile(x,'tick')]]});
  seen.forEach(owned);assert.ok(!m.trace.includes('SpotActive')&&!m.trace.includes('StopPreparedOd'));assert.ok(!m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop'));failedOver(r,m)});
 await test('12-21 residual: a run between FailoverMode and RecordStart fails at PromotionPolicy with no lease and no write, and the failover goes on',async()=>{
  const{r,m,seen}=await lossPrepare({at:'RecordStart',runs:[['ecs-stopped',ecsStopped],['tick',schedulerTick]]});
  for(const s of seen){assert.equal(s.status,'FAIL',s.k);assert.equal(s.trace.at(-2),'PromotionPolicy',s.k+' '+s.trace.slice(-3).join(','));assert.ok(!s.trace.includes('Bootstrap'),s.k);assert.deepEqual(s.writes,[],s.k)}
  failedOver(r,m)});
 await test('holder-loss record: the event run records the interruption notice before it moves the mode',async()=>{const{r,m}=await lossPrepare();failedOver(r,m);
  const keys=m.writes.filter(x=>x.operation==='ddb:Update').map(x=>x.key);assert.ok(keys.indexOf('instance#'+raceSpot)>=0&&keys.indexOf('instance#'+raceSpot)<keys.indexOf('mode'),keys.join(','));
  assert.ok(m.trace.indexOf('RecordHolderLoss')<m.trace.indexOf('FailoverMode'));assert.ok(holderRecord(m).interruptionAt&&!holderRecord(m).terminatingAt)});
 await test('holder-loss record: an ASG terminate hook on the holder records terminatingAt, not interruptionAt',async()=>{const{r,m}=await lossPrepare({input:holderTerminate});failedOver(r,m);assert.ok(holderRecord(m).terminatingAt&&!holderRecord(m).interruptionAt)});
 for(const[field,input,added]of[['interruptionAt',lossEvent,null],['terminatingAt',holderTerminate,null],['terminatingAt',lossEvent,'interruptionAt']])
  await test('holder-loss record: a '+field+' recorded first is kept'+(added?', and '+added+' is added':''),async()=>{const{r,m}=await lossPrepare({input,edit:x=>interruptedSpot(x,{at:fixed-25000,field})});failedOver(r,m);
   assert.equal(holderRecord(m)[field].N,String(fixed-25000));if(added)assert.ok(holderRecord(m)[added])});
 // The child prepares are unchanged: guard-signal recorded its notice before its request, guard-health has none by design.
 const healthPrepare=()=>{const m=failingRefresh(null);m.store.set('instance#'+raceSpot,{...holderRecord(m),pk:{S:'instance#'+raceSpot},healthFailures:{N:'1'}});return m};
 for(const[label,input]of[['guard-signal',async()=>guardPrepare()],['open-missed',async()=>({trigger:'manual',scheduledTime:childTime('day-open','MOCK','OpenMissed'),action:'prepare',reason:'open-missed'})],['guard-health',async()=>{const m=healthPrepare();await replay(readDoc('od-standby'),m,guardHealth(),1500);const sent=m.writes.filter(x=>x.operation==='startExecution').map(x=>JSON.parse(x.args.Input)).filter(x=>x.action==='prepare');assert.equal(sent.length,1);return sent[0]}]])
  await test('holder-loss record: a '+label+' prepare records nothing and moves the mode as before',async()=>{const request=await input();const{r,m}=await lossPrepare({input:()=>request});failedOver(r,m);
   assert.ok(!m.trace.includes('RecordHolderLoss')&&m.trace.includes('FailoverMode'));assert.ok(!holderRecord(m).interruptionAt&&!holderRecord(m).terminatingAt)});
 for(const[label,input]of[['a rebalance recommendation',m=>guardSignal(m,'EC2 Instance Rebalance Recommendation')],["another host's notice",m=>guardSignal(m,'EC2 Spot Instance Interruption Warning','i-0000000000000000f')]])
  await test('holder-loss record: '+label+' is ignored with no record',async()=>{const m=raceFixture([readyResult()],{},{holder:raceSpot});const r=await replay(readDoc('od-standby'),m,input(m),1500);ended(r,m,'EventIgnored');noWrites(m);assert.ok(!holderRecord(m).interruptionAt&&!holderRecord(m).rebalanceAt)});
 // Refusals and failures of the record.
 await test('holder-loss record: a duplicate event run that loses the mode after its Bootstrap is refused here, records nothing and releases',async()=>{
  const m=lateDuplicate(x=>{preparing(x,x.now);interruptedSpot(x,{at:x.now-100})});const r=await replay(readDoc('od-standby'),m,lossEvent(m),1500);ended(r,m,'PrepareOwnedByPeer');
  assert.ok(m.trace.includes('RecordHolderLoss')&&!m.trace.includes('FailoverMode'));assert.deepEqual(holderWrites(m),[]);assert.equal(holderRecord(m).interruptionAt.N,String(fixed-100));assert.deepEqual(awsWrites(m),[]);assert.equal(m.store.has('lock#runtime'),false)});
 await test('holder-loss record: a lease lost before it ends Failed with no record, no mode change and no OD start',async()=>{
  const m=withHook(raceFixture([readyResult()],{},{holder:raceSpot}),async(s,x)=>{if(s==='RecordHolderLoss'&&!x.attempt)foreignLease(x,600000)});const r=await replay(readDoc('od-standby'),m,lossEvent(m),1500);
  assert.equal(r.status,'FAIL');assert.ok(m.trace.includes('PeerPrepareChoice')&&!m.trace.includes('FailoverMode'),m.trace.slice(-6).join(','));assert.deepEqual(holderWrites(m),[]);assert.equal(m.store.get('mode').state.S,'spot-active');assert.deepEqual(awsWrites(m),[]);assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard')});
 await test('holder-loss record: any other error of the record goes to Failure, not to the peer check',async()=>{
  const m=raceFixture([readyResult()],{},{holder:raceSpot,failAt:'RecordHolderLoss',error:'DynamoDb.InternalServerError'});const r=await replay(readDoc('od-standby'),m,lossEvent(m),1500);
  assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes('ReadPeerMode')&&!m.trace.includes('FailoverMode'),m.trace.slice(-6).join(','));assert.deepEqual(holderWrites(m),[]);assert.equal(m.store.get('mode').state.S,'spot-active');assert.deepEqual(awsWrites(m),[])});
 await test('holder-loss record: FailoverMode refused after it keeps the true notice, leaves the mode and starts nothing',async()=>{
  const m=withHook(raceFixture([readyResult()],{},{holder:raceSpot}),async(s,x)=>{if(s==='FailoverMode'&&!x.attempt)x.store.set('maintenance',{pk:{S:'maintenance'}})});const r=await replay(readDoc('od-standby'),m,lossEvent(m),1500);
  assert.equal(r.status,'FAIL');assert.ok(holderRecord(m).interruptionAt);assert.equal(m.store.get('mode').state.S,'spot-active');assert.deepEqual(awsWrites(m),[])});
 await test('holder-loss record: a terminate hook after the interruption notice is refused at PrepareGate with no write',async()=>{
  const m=interruptedSpot(peerFixture(fixed-2000));const r=await replay(readDoc('od-standby'),m,holderTerminate(m),1500);ended(r,m,'PrepareOwnedByPeer');noWrites(m);assert.ok(!holderRecord(m).terminatingAt)});

 // 3c. A refresh of a holder that has its Spot interruption notice.
 await test('12-08 replay: a refresh failing 9 s after the holder notice records the failure, releases and ends holder-leaving',async()=>{const m=failingRefresh({at:fixed-9000});const r=await replay(readDoc('od-standby'),m,guardHealth(),1500);ended(r,m,'HolderLeaving');
  assert.equal(m.store.get('instance#'+raceSpot).healthFailures.N,'1');assert.equal(m.store.has('lock#runtime'),false);assert.equal(preparesSent(m),0)});
 await test('holder leaving: a second failure after the notice still asks for a prepare, the way back if the holder-loss prepare failed',async()=>{const m=failingRefresh({at:fixed-60000,healthFailures:1});const r=await replay(readDoc('od-standby'),m,guardHealth(),1500);assert.ok(!m.trace.includes('HolderLeaving'));assert.equal(m.store.get('instance#'+raceSpot).healthFailures.N,'2');assert.equal(preparesSent(m),1)});
 for(const[label,make,prepares]of[['without a notice the first failure fails',()=>failingRefresh(null),0],['a notice 10 minutes old no longer explains it',()=>failingRefresh({at:fixed-600000}),0],['without a notice a second failure still asks for a prepare',()=>{const m=failingRefresh(null);m.store.get('instance#'+raceSpot).healthFailures={N:'1'};return m},1]])
  await test('holder leaving: '+label,async()=>{const m=make();const r=await replay(readDoc('od-standby'),m,guardHealth(),1500);assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes('HolderLeaving'));assert.equal(preparesSent(m),prepares)});

 // 3d. The same refresh failure when the holder-loss prepare has already moved the mode (#152).
 {
 for(const[site,refusal]of Object.entries(REFRESH_REFUSALS)){
  const run=(m,label='refresh')=>replay(readDoc('od-standby'),m,guardHealth(),1500,label),on=' ('+site+')';
  const moved=(notice,move)=>supersededRefresh(notice,move,refusal.at);
  const marked=m=>withHook(m,async(s,x)=>{if(s===site&&x.mark===undefined)x.mark=x.writes.length});
  const writesAfter=m=>m.writes.slice(m.mark).map(w=>w.operation+(w.key?' '+w.key:''));
  const failures=m=>m.store.get('instance#'+raceSpot)?.healthFailures?.N??'0';
  const superseded=(r,m,state)=>{ended(r,m,'RefreshSuperseded');assert.equal(m.calls.filter(x=>x.state===site).length,3,'the retry is kept');if(site==='FenceRefreshSpotSmoke')assert.equal(sent(m,'RefreshSpotSmoke'),0,'nothing ran on the host');
   assert.deepEqual((m.caught??[]).map(c=>[c.state,c.next,c.errorOutput.Error,c.assigned.refreshError,c.assigned.refreshCause]),[[site,refusal.classify,'DynamoDb.TransactionCanceledException','DynamoDb.TransactionCanceledException',cancelCause(refusal.reasons)]],'the Catch keeps the exact Error and Cause');
   assert.equal(failures(m),'0','no failure is recorded');assert.equal(m.store.get('mode').state.S,state,'the mode is not written');assert.equal(m.store.has('lock#runtime'),false,'its own lease is released');
   assert.deepEqual(writesAfter(m),['ddb:Delete lock#runtime'],'the release is the only write after the refusal');assert.equal(preparesSent(m),0)};
  await test('12-10 replay: a refresh refused on the mode alone after the holder-loss prepare moved it ends refresh-superseded, with no failure recorded and only its own lease released'+on,async()=>{const m=marked(moved());const r=await run(m);superseded(r,m,'failover-prep')});
  for(const[label,notice,move,state]of[
   ['the promotion already done: od-active and the address on the On-Demand host',{at:fixed-17000},x=>{preparing(x,x.now);x.store.get('mode').state.S='od-active';x.o.holder=OD},'od-active'],
   ['an ASG terminate hook as the notice',{at:fixed-17000,field:'terminatingAt'},undefined,'failover-prep'],
   ['a notice just under 10 minutes old at the read',{at:fixed-600000+15000},undefined,'failover-prep']])
   await test('refresh superseded: '+label+on,async()=>{const m=marked(moved(notice,move));const r=await run(m);superseded(r,m,state)});
  // Every other case keeps its path to Failed: the classification refuses any other Cause, and the fresh reads refuse any
  // other state. Nothing is recorded, nothing is asked of a prepare, and a lease another run holds is left to it.
  const refused=(r,m)=>{assert.equal(r.status,'FAIL',m.trace.slice(-6).join(','));assert.ok(!m.trace.includes('ReleaseRefreshSuperseded')&&!m.trace.includes('RefreshSuperseded'));assert.equal(failures(m),'0');assert.equal(preparesSent(m),0)};
  const at=(m,state,fn)=>withHook(m,async(s,x)=>{if(s===state&&!x.edited){x.edited=true;fn(x)}});
  const scripted=reasons=>m=>{m.o.failures={[site]:[0,1,2].map(()=>({error:'DynamoDb.TransactionCanceledException',cause:cancelCause(reasons)}))};return m};
  const guardLease=m=>assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard');
  for(const[label,make,reread,check]of[
   ['the lease alone refused, the mode not moved',()=>at(failingRefresh({at:fixed-17000}),site,x=>foreignLease(x,600000)),false,guardLease],
   ['the mode and the lease refused together',()=>at(moved(),site,x=>foreignLease(x,600000)),false,guardLease],
   ['the maintenance and the mode refused together',()=>at(moved(),site,x=>x.store.set('maintenance',{pk:{S:'maintenance'}})),false],
   ['a conflict on the mode, not a refusal',()=>scripted(refusal.conflict)(moved()),false],
   ['the reasons of a transaction of another shape',()=>scripted(refusal.other)(moved()),false],
   ['any other error',()=>{const m=moved();m.o.failAt=site;m.o.error='States.Timeout';return m},false],
   ['a disarm, refused on the mode alone like the move',()=>at(failingRefresh({at:fixed-17000}),site,x=>{x.store.get('mode').enabled.BOOL=false}),true],
   ['another approval',()=>at(moved(),site,x=>{x.store.get('mode').approvalRef.S='MOCK-other'}),true],
   ['degraded',()=>moved(undefined,x=>{preparing(x,x.now);x.store.get('mode').state.S='degraded'}),true],
   ['failback',()=>moved(undefined,x=>{preparing(x,x.now);x.store.get('mode').state.S='failback'}),true],
   ['no notice on the target',()=>moved(null),true],
   ['a notice 10 minutes old',()=>moved({at:fixed-600000}),true],
   ['a notice later than now',()=>moved({at:fixed+60000}),true],
   ['a record of another group',()=>{const m=moved();m.store.get('instance#'+raceSpot).asg.S='ec-portfolio-demo-other';return m},true],
   ['the address with a third instance',()=>moved(undefined,x=>{preparing(x,x.now);x.o.holder='i-0000000000000000f'}),true],
   ['the address unassociated',()=>moved(undefined,x=>{preparing(x,x.now);x.o.holder=''}),true],
   ['maintenance after the refusal',()=>at(moved(),'ReadSupersedeMode',x=>x.store.set('maintenance',{pk:{S:'maintenance'}})),true],
   ['the lease taken over after the refusal',()=>at(moved(),'ReadSupersedeLease',x=>foreignLease(x,600000)),true,guardLease],
   ['past writeUntil',()=>at(moved(),'ReadSupersedeLease',x=>{x.now=fixed+vars.write_window_ms+1;x.store.get('instance#'+raceSpot).interruptionAt.N=String(x.now-1000)}),true],
   ['a redriven execution',()=>at(moved(),'ReadSupersedeMode',x=>{x.o.redrive=1}),true]])
   await test('refresh superseded refused: '+label+on,async()=>{const m=make();const r=await run(m);refused(r,m);assert.equal(m.trace.includes('SupersededChoice'),reread,'the fresh reads are reached only on the mode-alone refusal');check?.(m)});
 }
  await test('refresh superseded static: the transaction, its retry and HealthFailureChoice are kept; only a cancellation reaches the classification; the new states only read and release',()=>{
   const d=readDoc('od-standby'),s=d.States,record=s.RecordHealthFailure;
   assert.deepEqual(record.Arguments.TransactItems.map(x=>Object.keys(x)[0]+' '+Object.values(x)[0].Key.pk.S),['ConditionCheck maintenance','ConditionCheck mode','Update lock#runtime',"Update {% 'instance#' & $target %}"],'the reason positions the classification names');
   assert.deepEqual(record.Retry,[{ErrorEquals:['DynamoDb.TransactionCanceledException'],IntervalSeconds:1,MaxAttempts:2,BackoffRate:2,JitterStrategy:'FULL'}]);
   assert.deepEqual(record.Catch.map(c=>[c.ErrorEquals,c.Next,Object.keys(c.Assign??{}).sort()]),[[['DynamoDb.TransactionCanceledException'],'ClassifyRefreshConflict',['refreshCause','refreshError']],[['States.ALL'],'Failure',[]]]);
   assert.ok(record.Arguments.TransactItems[1].ConditionCheck.ConditionExpression.includes('#state IN (:s0)')&&record.Arguments.TransactItems[1].ConditionCheck.ExpressionAttributeValues[':s0'].S==='spot-active','the mode condition is kept');
   assert.deepEqual([s.ClassifyRefreshConflict.Choices.map(c=>c.Next),s.ClassifyRefreshConflict.Default,s.SupersededChoice.Choices.map(c=>c.Next),s.SupersededChoice.Default],[['ReadSupersedeMode'],'Failure',['ReleaseRefreshSuperseded'],'Failure']);
   assert.deepEqual([s.HealthFailureChoice.Choices.map(c=>c.Next),s.HealthFailureChoice.Default],[['FenceRequestHealthFailover','ReleaseHolderLeaving'],'Failure']);assert.ok(!s.HealthFailureChoice.Choices[1].Condition.includes('terminatingAt'),'HealthFailureChoice is unchanged');
   const added=['ClassifyRefreshConflict','ClassifyRefreshFence','ReadSupersedeMode','ReadSupersedeMaintenance','ReadSupersedeRecord','ReadSupersedeAddress','ReadSupersedeLease','SupersededChoice','ReleaseRefreshSuperseded','RefreshSuperseded'];
   const into=n=>Object.entries(s).filter(([k,v])=>!added.includes(k)&&(v.Next===n||v.Default===n||(v.Choices??[]).some(c=>c.Next===n)||(v.Catch??[]).some(c=>c.Next===n))).map(([k])=>k);
   assert.deepEqual(into('ClassifyRefreshConflict'),['RecordHealthFailure'],'reached only from the refused record');assert.deepEqual(into('ClassifyRefreshFence'),['FenceRefreshSpotSmoke'],'reached only from the refused fence');for(const n of added.slice(2))assert.deepEqual(into(n),[],n+' is reached only through the classification');
   const get='arn:aws:states:::dynamodb:getItem';
   assert.deepEqual(added.filter(n=>s[n].Type==='Task').map(n=>s[n].Resource),[get,get,get,'arn:aws:states:::aws-sdk:ec2:describeAddresses',get,'arn:aws:states:::aws-sdk:dynamodb:transactWriteItems'],'reads and the release only');
   assert.deepEqual(s.ReleaseRefreshSuperseded.Arguments.TransactItems.map(x=>Object.keys(x)[0]+' '+Object.values(x)[0].Key.pk.S),['ConditionCheck maintenance','ConditionCheck mode','Delete lock#runtime'],'the fenced release deletes only its own lease');
   for(const n of added.filter(n=>s[n].Type==='Task'&&n!=='ReleaseRefreshSuperseded'))assert.deepEqual(s[n].Catch,[{ErrorEquals:['States.ALL'],Next:'Failure'}],n);
   assert.deepEqual(s.RefreshSuperseded.Output,{outcome:'refresh-superseded'})});
 }

 // 4. The day in its observed order, with every run that failed on 12-08 now ending as designed: origin-guard records the notice
 // while the event run's Bootstrap conflicts with its FencePrepare, a refresh of the leaving holder fails, the event run
 // prepares, the OD's pending notice arrives during the boot, and the address reads unassociated before the OD holds it.
 // The guard-signal duplicate is the one the retried FencePrepare now starts.
 await test('12-08 replay: notice, conflict, failing refresh, prepare, duplicate, OD notice and an unassociated read: one failover and no failed run',async()=>{const seen={};
  const at=async(x,k,fn)=>{const from=x.trace.length;const r=await fn();seen[k]={status:r.status,last:x.trace.at(-1),trace:x.trace.slice(from)}};
  const m=raceFixture([notReady(),readyResult()],{PollBoot:async x=>{await at(x,'duplicate',()=>replay(readDoc('od-standby'),x,guardPrepare(),1500,'duplicate'));await at(x,'pending',()=>guardRun(x,odStateEvent(x,'pending'),'od-pending'))}},{holder:raceSpot,commandFailAt:['RefreshSpotSmoke']});
  addressGap(m,'ReadOdPromotion',2,readers.ReadOdPromotion.after);
  await at(m,'guard',()=>noticeRunAt(m,{FencePrepare:1}));
  await at(m,'health',()=>replay(readDoc('od-standby'),m,guardHealth(),1500,'health'));
  await at(m,'event',()=>replay(readDoc('od-standby'),m,guardSignal(m,'EC2 Spot Instance Interruption Warning'),4000,'event'));if(m.hookError)throw m.hookError;
  for(const[k,v]of Object.entries(seen))assert.equal(v.status,'PASS',k+' '+v.trace.slice(-5).join(','));
  assert.equal(seen.guard.trace.filter(s=>s==='FencePrepare').length,1);assert.equal(m.calls.filter(x=>x.state==='FencePrepare').length,2);
  assert.equal(seen.health.last,'HolderLeaving');assert.equal(seen.duplicate.last,'PrepareOwnedByPeer');assert.equal(seen.pending.last,'PrepareOwnsFailover');
  assert.equal(seen.event.trace.filter(s=>s==='ReadOdPromotion').length,3);assert.ok(seen.event.trace.includes('FailoverMode'));
  assert.equal(preparesSent(m),1);assert.equal(m.o.holder,OD);assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1);assert.equal(m.store.get('day#2026-10-21').starts.N,'1');assert.equal(m.store.has('lock#runtime'),false)});
}
// 2026-12-09 13:24 (P0) and 13:30 (P1). EC2 errors take the shape Step Functions reports for a JSONata AWS SDK integration:
// Error Ec2.Ec2Exception, and the EC2 message, with no EC2 error code, as Cause. The Request ID is synthetic.
export const ec2Cause=(message,status=400,attempts=1)=>`${message} (Service: Ec2, Status Code: ${status}, Request ID: f0e1d2c3-b4a5-4697-8899-aabbccddeeff)`+(attempts?` (SDK Attempt Count: ${attempts})`:'');
export const staleEniError=(eni,extra={})=>({error:'Ec2.Ec2Exception',cause:ec2Cause(`The networkInterface ID '${eni}' does not exist`),...extra});
export const accessDeniedError=()=>({error:'Ec2.Ec2Exception',cause:ec2Cause('You are not authorized to perform this operation. User: arn:aws:sts::111111111111:assumed-role/ec-portfolio-demo-origin-guard/MOCK is not authorized to perform: ec2:AssociateAddress because no identity-based policy allows the ec2:AssociateAddress action',403)});
export const SPOT_ENI=eniOf(SPOT);
// The origin-guard child of a prepare (PromoteOd): failover-prep, OD running with a fresh proof, the Spot holder going away.
// At ReReadTarget the Spot is gone and the address still names its deleted interface with no instance (the 12-09 StableSnapshot).
export const promoteOdChild=({failures=[],gone=true,...extra}={})=>{const md=fixture().store.get('mode');md.state.S='failover-prep';md.scope.S='production';delete md.armedUntil;
 return fixture({mode:md,holder:SPOT,spots:[SPOT],desired:1,spotState:'shutting-down',odState:'running',odPublic:true,
  instanceRecord:{pk:{S:'instance#'+SPOT},asg:{S:vars.asg_name},firstInServiceAt:{N:String(fixed-3600000)},interruptionAt:{N:String(fixed-240000)}},
  ready:{[OD]:{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(fixed-1000)},validUntil:{N:String(fixed+600000)}}},
  day:{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(fixed-300000)},odDeadline:{N:String(Date.parse('2026-10-21T13:00:00.000Z'))},starts:{N:'2'}},
  failures:{Associate:failures},
  midHook:async(state,m)=>{if(gone&&state==='ReReadTarget'&&!m.gone){m.gone=true;m.o.holder='';m.o.staleEni=SPOT_ENI;m.o.spots=[];m.o.desired=0;m.o.spotState='terminated'}},...extra})};
export const promoteOdInput=()=>({trigger:'manual',scheduledTime:'manual-MOCK-PromoteOd',intent:'promote-od'});
// 13:30: degraded after that promotion failed, the address held by no instance (still naming the gone interface), and OD
// running since odLaunchAt with the proof of this start (readyAt after odStartedAt and the LaunchTime). odDeadline is 22:00.
export const unheldOd=({ready={},day={},...extra}={})=>{const md=fixture().store.get('mode');md.state.S='degraded';md.scope.S='production';delete md.armedUntil;
 return fixture({mode:md,holder:'',staleEni:SPOT_ENI,spots:[],desired:0,odState:'running',odPublic:true,childNoChange:true,odLaunchAt:fixed-600000,
  ready:{[OD]:{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(fixed-420000)},validUntil:{N:String(fixed+180000)},...ready}},
  day:{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(fixed-660000)},odDeadline:{N:String(Date.parse('2026-10-21T13:00:00.000Z'))},starts:{N:'2'},...day},...extra})};
// The same state at another clock: the day item under that JST date, the start, proof and launch moved with it. odDeadline
// lies two hours ahead, past 22:00 at night, only so that the prepare window alone decides.
export const unheldOdAt=at=>{const m=unheldOd();m.now=Date.parse(at);const d=m.store.get('day#2026-10-21');d.odStartedAt.N=String(m.now-660000);d.odDeadline.N=String(m.now+7200000);m.store.get('ready#'+OD).readyAt.N=String(m.now-420000);m.o.odLaunchAt=m.now-600000;
 const key='day#'+new Date(m.now+32400000).toISOString().slice(0,10);if(key!=='day#2026-10-21'){m.store.set(key,{...d,pk:{S:key}});m.store.delete('day#2026-10-21')}return m};
// od-active on OD for over an hour with a healthy Spot InService for 15 minutes: everything a failback needs but the starts.
export const failbackReady=starts=>{const md=fixture().store.get('mode');md.state.S='od-active';md.scope.S='production';delete md.armedUntil;return fixture({mode:md,odState:'running',odPublic:true,holder:OD,spots:[SPOT],desired:1,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:String(starts)},failbacks:{N:'0'}},instanceRecord:{pk:{S:'instance#'+SPOT},firstInServiceAt:{N:String(fixed-900001)}}})};
export const adoptRequested=(m,from=0)=>m.writes.slice(from).find(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='unheld-od-adopt');
// One origin-guard tick, then the od-standby run it asked for, on the same store. The real promote-od child runs when the
// parent first reads the address after PromoteOd; by then AWS has finished with the gone interface unless keepStale.
export async function adoptRun(m,{tickDoc=readDoc('origin-guard'),childDoc=readDoc('od-standby'),keepStale=false,promote=true}={}){
 const from=m.writes.length,tick=await replay(tickDoc,m,{trigger:'manual',scheduledTime:'manual-adopt-tick-'+m.now,intent:'reconcile'},1500,'adopt-tick-'+m.now);
 const request=adoptRequested(m,from);if(!request)return {tick,from};
 const hook=m.o.midHook;m.o.midHook=async(state,x)=>{if(hook)await hook(state,x);if(promote&&state==='ReadOdPromotion'&&!x.promoted){x.promoted=true;if(!keepStale)delete x.o.staleEni;x.promotion=await guardPromote(x)}};
 const child=await replay(childDoc,m,JSON.parse(request.args.Input),3000,'adopt-child');m.o.midHook=hook;return {tick,child,from};
}
// #141: degraded after a failed adoption with the day's starts spent and the On-Demand host stopped, the address unheld, and a
// new healthy Spot of the group with a valid attestation that has not moved the address to itself.
export const unheldSpotSpentStarts=async()=>{const m=unheldOd({day:{starts:{N:'3'}}});m.o.failures={Associate:Array.from({length:8},()=>staleEniError(SPOT_ENI))};
  await adoptRun(m,{keepStale:true});m.now+=1800000;await adoptRun(m);m.o.odState='stopped';delete m.o.failures;m.now+=1800000;
  m.o.spots=[SPOT];m.o.desired=1;delete m.o.staleEni;m.o.spotState='running';
  m.store.set('ready#'+SPOT,{pk:{S:'ready#'+SPOT},instanceId:{S:SPOT},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(m.now-1000)},validUntil:{N:String(m.now+600000)}});return m};
async function eipRetryAdoptTests(test){
 const od=OD,dayKey='day#2026-10-21',guard=readDoc('origin-guard'),standby=readDoc('od-standby');
 const calls=(m,state)=>m.calls.filter(x=>x.state===state).length,seen=(m,state)=>m.trace.filter(x=>x===state).length;
 const ops=(m,op,from=0)=>m.writes.slice(from).filter(x=>x.operation===op).length,day=m=>m.store.get(dayKey),mode=m=>m.store.get('mode').state.S;
 const promote=(m,limit=2000)=>replay(guard,m,promoteOdInput(),limit);
 const degradedOnce=(r,m,associates=1)=>{assert.equal(r.status,'FAIL',m.trace.slice(-4).join(','));assert.equal(calls(m,'Associate'),associates);assert.equal(mode(m),'degraded');assert.equal(seen(m,'MarkDegraded'),1);assert.ok(!m.store.has('lock#runtime'))};

 // P0: the classification of the one observed EC2 failure. Every other error keeps its path to Failure.
 await test('P0 static: Ec2.Ec2Exception is caught only at Associate, keeps Error and Cause, and goes only to the classification',()=>{
  const names=new Map();for(const n of ['day-open','ready-check','day-close','origin-guard','od-standby'])for(const[k,st]of Object.entries(readDoc(n).States))for(const c of st.Catch??[])for(const e of c.ErrorEquals)if(e.startsWith('Ec2.'))names.set(n+'.'+k+':'+e,c);
  assert.deepEqual([...names.keys()].sort(),['od-standby.StartOd:Ec2.InsufficientInstanceCapacityException','origin-guard.Associate:Ec2.Ec2Exception','origin-guard.Associate:Ec2.InvalidNetworkInterfaceID.NotFoundException','origin-guard.Associate:Ec2.RequestLimitExceededException','origin-guard.Associate:Ec2.ThrottlingException'],'the earlier EC2 names are kept as they were and the only new name is Ec2.Ec2Exception');
  const c=names.get('origin-guard.Associate:Ec2.Ec2Exception');assert.equal(c.Next,'ClassifyAssociateError');assert.deepEqual(Object.keys(c.Assign).sort(),['associateCause','associateError']);
  assert.deepEqual(guard.States.Associate.Catch.map(x=>x.Next),['AssociateFailure','ClassifyAssociateError','Failure']);assert.deepEqual(guard.States.Associate.Catch.at(-1).ErrorEquals,['States.ALL']);
  const k=guard.States.ClassifyAssociateError;assert.equal(k.Choices.length,1);assert.equal(k.Choices[0].Next,'AssociateFailure');assert.equal(k.Default,'Failure');
  assert.equal(guard.States.RetryAssociate.Choices[0].Condition,'{% $attempts<8 %}');assert.equal(guard.States.RetryAssociate.Default,'Failure');assert.equal(guard.States.WaitRetryAssociate.Next,'StableSnapshot');assert.equal(guard.States.StableTarget.Choices[0].Next,'AssociationNeeded')});
 await test('P0 R1: a normal promotion (the Spot already gone and the address free) associates once, as before',async()=>{const m=promoteOdChild();m.o.midHook=async(s,x)=>{if(s==='ReReadTarget'){x.o.holder='';x.o.spots=[];x.o.desired=0;x.o.spotState='terminated'}};const r=await promote(m);
  assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(calls(m,'Associate'),1);assert.equal(seen(m,'ClassifyAssociateError'),0);assert.equal(m.o.holder,od);assert.equal(mode(m),'od-active');assert.equal(m.caught,undefined)});
 await test('P0 12-09 replay: the gone Spot\'s deleted interface is retried once, with a new snapshot and the same lease, and the address moves to OD',async()=>{
  const failure=staleEniError(SPOT_ENI),m=promoteOdChild({failures:[failure]});const r=await promote(m);
  assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(calls(m,'Associate'),2);assert.equal(m.o.holder,od);assert.equal(mode(m),'od-active');assert.equal(seen(m,'MarkDegraded'),0);
  assert.deepEqual(m.caught.map(c=>[c.state,c.next,c.errorOutput.Error,c.assigned.associateError,c.assigned.associateCause]),[['Associate','ClassifyAssociateError','Ec2.Ec2Exception','Ec2.Ec2Exception',failure.cause]],'the Catch keeps the exact Error and Cause');
  assert.equal(seen(m,'AssociateFailure'),1);assert.equal(seen(m,'StableSnapshot'),2,'a snapshot before each association, the second after the retry wait');
  const first=m.trace.indexOf('Associate'),second=m.trace.lastIndexOf('Associate'),between=m.trace.slice(first,second);
  for(const n of ['Release','Bootstrap','Failure'])assert.ok(!between.includes(n),'no '+n+' between the two associations');assert.ok(between.includes('FenceAssociate'),'the retry passes its own fence');
  assert.ok(!m.store.has('lock#runtime'))});
 for(const[label,make,setup]of[
  ['the error names the On-Demand interface',()=>[staleEniError(vars.od_eni_id)]],
  ['the error names an interface the address does not name',()=>[staleEniError('eni-0123456789abcdef0')]],
  ['the address names the On-Demand interface with no instance, and the error names it',()=>[staleEniError(vars.od_eni_id)],m=>{m.o.midHook=async(s,x)=>{if(s==='ReReadTarget'){x.o.holder='';x.o.staleEni=vars.od_eni_id;x.o.spots=[];x.o.desired=0;x.o.spotState='terminated'}}}],
  ['the holder is a running Spot host, not going away',()=>[staleEniError(SPOT_ENI)],m=>{m.o.midHook=undefined;m.o.spotState='running'}],
 ])await test('P0 no retry: '+label,async()=>{const m=promoteOdChild({failures:make()});setup?.(m);const r=await promote(m);degradedOnce(r,m);assert.equal(seen(m,'ClassifyAssociateError'),1);assert.equal(seen(m,'AssociateFailure'),0)});
 await test('P0 failback: the error naming the target Spot\'s own interface is not retried',async()=>{const m=failbackChild();m.o.failures={Associate:[staleEniError(SPOT_ENI)]};m.o.midHook=async(s,x)=>{if(s==='ReReadTarget'){x.o.holder='';x.o.staleEni=SPOT_ENI}};const r=await replay(guard,m,failbackInput(),2000);
  assert.equal(r.status,'FAIL',m.trace.join(','));assert.equal(calls(m,'Associate'),1);assert.equal(seen(m,'ClassifyAssociateError'),1);assert.equal(seen(m,'AssociateFailure'),0)});
 await test('P0 failback: the error naming the On-Demand interface (the address on it with no instance) is not retried',async()=>{const m=failbackChild();m.o.failures={Associate:[staleEniError(vars.od_eni_id)]};m.o.midHook=async(s,x)=>{if(s==='ReReadTarget'){x.o.holder='';x.o.staleEni=vars.od_eni_id}};const r=await replay(guard,m,failbackInput(),2000);
  assert.equal(r.status,'FAIL',m.trace.join(','));assert.equal(calls(m,'Associate'),1);assert.equal(seen(m,'AssociateFailure'),0)});
 await test('P0 already on OD at entry: no association at all',async()=>{const m=promoteOdChild({gone:false,holder:od,spots:[],desired:0});const r=await promote(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(calls(m,'Associate'),0);assert.equal(mode(m),'od-active')});
 await test('P0 uncertain outcome: the association took effect behind the error; the retry reads OD as the holder and never associates again',async()=>{const m=promoteOdChild({failures:[staleEniError(SPOT_ENI,{applied:true})]});const r=await promote(m);
  assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(calls(m,'Associate'),1);assert.equal(seen(m,'StableSnapshot'),2);assert.equal(m.trace.filter(x=>x==='AssociationNeeded').length,2);assert.equal(m.o.holder,od);assert.equal(mode(m),'od-active')});
 await test('P0 access denied (Ec2.Ec2Exception, 403) is never retried, and its Cause is kept',async()=>{const failure=accessDeniedError(),m=promoteOdChild({failures:[failure]});const r=await promote(m);degradedOnce(r,m);assert.equal(m.caught[0].assigned.associateCause,failure.cause);assert.equal(seen(m,'AssociateFailure'),0)});
 const stale=`The networkInterface ID '${SPOT_ENI}' does not exist`;
 for(const[label,failure]of[
  ['an empty Cause',{error:'Ec2.Ec2Exception',cause:''}],['no Cause',{error:'Ec2.Ec2Exception',cause:undefined}],['a number as Cause',{error:'Ec2.Ec2Exception',cause:400}],
  ['an allocation that does not exist',{error:'Ec2.Ec2Exception',cause:ec2Cause("The allocation ID 'eipalloc-00000000000000001' does not exist")}],
  ['an invalid parameter',{error:'Ec2.Ec2Exception',cause:ec2Cause('Value () for parameter networkInterface is invalid. The value cannot be empty')}],
  ['status 500',{error:'Ec2.Ec2Exception',cause:ec2Cause(stale,500)}],['status 403',{error:'Ec2.Ec2Exception',cause:ec2Cause(stale,403)}],
  ['another service',{error:'Ec2.Ec2Exception',cause:ec2Cause(stale).replace('Service: Ec2','Service: Ssm')}],
  ['no Request ID',{error:'Ec2.Ec2Exception',cause:`${stale} (Service: Ec2, Status Code: 400)`}],
  ['a prefix',{error:'Ec2.Ec2Exception',cause:'Error: '+ec2Cause(stale)}],['a suffix',{error:'Ec2.Ec2Exception',cause:ec2Cause(stale)+' retry'}],
  ['an upper-case interface ID',{error:'Ec2.Ec2Exception',cause:ec2Cause(stale.replace(SPOT_ENI,SPOT_ENI.toUpperCase()))}],
  ['"does not exist" alone',{error:'Ec2.Ec2Exception',cause:ec2Cause(`The networkInterface ID '${SPOT_ENI}' was not found; the resource does not exist`)}],
  ['the same Cause under another Error',{error:'Ec2.SdkClientException',cause:ec2Cause(stale)}],
  ['a task timeout',{error:'States.Timeout',cause:'Task timed out'}],
 ])await test('P0 unknown Cause, no retry: '+label,async()=>{const m=promoteOdChild({failures:[failure]});const r=await promote(m);degradedOnce(r,m);assert.equal(seen(m,'AssociateFailure'),0)});
 await test('P0 the classification accepts the observed Cause with and without the SDK attempt suffix only',async()=>{for(const[cause,ok]of[[ec2Cause(stale),true],[ec2Cause(stale,400,0),true],[ec2Cause(stale,400,3),true],[ec2Cause(stale.replace(SPOT_ENI,'eni-0a1b2c3d')),false]]){const m=promoteOdChild({failures:[{error:'Ec2.Ec2Exception',cause}]});const r=await promote(m);assert.equal(r.status==='PASS',ok,cause)}});
 await test('P0 exhaustion: the interface still named after 8 attempts ends the run degraded, bounded, with the lease released',async()=>{const m=promoteOdChild({failures:Array.from({length:20},()=>staleEniError(SPOT_ENI))});let t0;const hook=m.o.midHook;m.o.midHook=async(s,x)=>{await hook(s,x);if(s==='Associate'&&t0===undefined)t0=x.now};const r=await promote(m,4000);
  degradedOnce(r,m,8);assert.equal(seen(m,'AssociateFailure'),8);assert.ok(m.now-t0>=7*15000&&m.now-t0<300000,'about 7 retry waits: '+(m.now-t0));assert.equal(day(m).starts.N,'2')});
 await test('P0 the lease taken from the run during the retry wait: no second association, and the other lease is kept',async()=>{const m=promoteOdChild({failures:[staleEniError(SPOT_ENI)]});const hook=m.o.midHook;m.o.midHook=async(s,x)=>{await hook(s,x);if(s==='StableReadInstances'&&calls(x,'Associate')===1&&!x.taken){x.taken=true;foreignLease(x,600000)}};const r=await promote(m);
  assert.equal(r.status,'FAIL');assert.equal(calls(m,'Associate'),1);assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard');assert.equal(mode(m),'failover-prep','a run without the lease never marks degraded')});
 await test('P0 maintenance during the retry wait: the next fence refuses, no second association',async()=>{const m=promoteOdChild({failures:[staleEniError(SPOT_ENI)]});const hook=m.o.midHook;m.o.midHook=async(s,x)=>{await hook(s,x);if(s==='StableReadInstances'&&calls(x,'Associate')===1)x.store.set('maintenance',{pk:{S:'maintenance'}})};const r=await promote(m);assert.equal(r.status,'FAIL');assert.equal(calls(m,'Associate'),1)});
 await test('P0 a guard tick during the retry loop waits for the lease and writes nothing; the loop keeps its lease and finishes',async()=>{let tick;const m=promoteOdChild({failures:[staleEniError(SPOT_ENI)]});const hook=m.o.midHook;m.o.midHook=async(s,x)=>{await hook(s,x);if(s==='StableReadInstances'&&calls(x,'Associate')===1&&!tick){tick={};const n=x.writes.length,from=x.trace.length;const r=await replay(guard,x,{trigger:'manual',scheduledTime:'manual-competing-promote',intent:'promote-od'},1500,'guard');tick={status:r.status,writes:x.writes.length-n,trace:x.trace.slice(from)}}};const r=await promote(m,4000);
  assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(tick.writes,0,'the competing run wrote nothing: '+tick.trace.join(','));assert.equal(tick.trace.at(-2),'BootstrapBusy');assert.equal(calls(m,'Associate'),2);assert.equal(m.o.holder,od)});

 // P1: adopting the unheld, proved OD in degraded instead of stopping it.
 await test('P1 static: the adoption sits just before the stop it replaces, falls back to that stop, and never starts OD or writes the desired image',()=>{
  const c=guard.States.Reconcile.Choices,i=c.findIndex(x=>x.Next==='ReadAdoptReady');assert.ok(i>0);assert.equal(c[i+1].Next,'BootstrapStop');assert.match(c[i+1].Condition,/\$not\(\$mode\.state\.S in \['failover-prep','od-active','failback'\]\)/);
  assert.equal(guard.States.AdoptChoice.Default,'BootstrapStop');assert.equal(guard.States.ReadAdoptReady.Next,'AdoptChoice');assert.equal(guard.States.Dispatch.Choices[0].Next,'FenceRequestAdopt');assert.equal(guard.States.FenceRequestAdopt.Arguments.TransactItems[1].ConditionCheck.ExpressionAttributeValues[':s0'].S,'degraded');
  assert.equal(standby.States.Supervision.Choices[0].Next,'AdoptGate');assert.equal(standby.States.Supervision.Choices[0].Condition,"{% $request.reason='unheld-od-adopt' %}");for(const n of ['AdoptGate','AdoptChoice'])assert.equal(standby.States[n].Default,'AdoptDeclined');assert.equal(standby.States.AdoptDeclined.Type,'Succeed');
  assert.equal(standby.States.PathChoice.Choices[0].Next,'AdoptMode');
  const reach=new Set(),q=['AdoptMode'];while(q.length){const n=q.shift();if(reach.has(n))continue;reach.add(n);const st=standby.States[n];q.push(...[st.Next,st.Default,...(st.Choices??[]).map(x=>x.Next),...(st.Catch??[]).map(x=>x.Next)].filter(Boolean))}
  for(const n of ['StartOd','FenceStartOd','RecordStart','SetDesiredSha','FenceSetDesiredSha','FailoverMode','EnableOdPublic','StopOd','FenceStopOd'])assert.ok(!reach.has(n),'the adoption cannot reach '+n);
  assert.ok(![...reach].some(n=>/:(startInstances|putParameter|stopInstances|setDesiredCapacity)$/.test(standby.States[n].Resource??'')));assert.ok(reach.has('OdReadiness')&&reach.has('PromoteOd')&&reach.has('OdEndToEnd'));
  const tx=standby.States.AdoptMode.Arguments.TransactItems,key=x=>Object.values(x)[0].Key.pk.S;assert.deepEqual(tx.map(key),['maintenance','mode','lock#runtime','standby-hold','{% $dayKey %}','ready#'+od]);
  const up=tx[1].Update;assert.equal(up.ExpressionAttributeValues[':newState'].S,'failover-prep');assert.match(up.ConditionExpression,/#state IN \(:s0\)/);assert.equal(up.ExpressionAttributeValues[':s0'].S,'degraded');
  assert.equal(tx[4].Update.ConditionExpression,'(attribute_not_exists(adopts) OR adopts < :max) AND odStartedAt = :observed AND odDeadline >= :minDeadline');assert.equal(tx[4].Update.UpdateExpression,'SET adoptedAt = :now ADD adopts :one');assert.equal(tx[4].Update.ExpressionAttributeValues[':max'].N,'1');
  assert.ok(standby.States.AdoptMode.Assign.ownsMode===true&&standby.States.AdoptMode.Assign.odBootAt)});
 await test('P1 13:30 replay: the proved OD is adopted, proved again and promoted; no start, no stop, starts and the desired image unchanged',async()=>{const m=unheldOd();const {tick,child,from}=await adoptRun(m);
  assert.equal(tick.status,'PASS',m.trace.join(','));assert.equal(child.status,'PASS',m.trace.slice(-6).join(','));assert.equal(m.promotion.status,'PASS');
  for(const op of ['startInstances','stopInstances','putParameter','setDesiredCapacity'])assert.equal(ops(m,op,from),0,op);assert.ok(!odStopRequested(m,from));
  assert.equal(mode(m),'od-active');assert.equal(m.o.holder,od);assert.ok(!m.store.has('lock#runtime'));
  assert.equal(day(m).starts.N,'2');assert.equal(day(m).odStartedAt.N,String(fixed-660000));assert.equal(day(m).odDeadline.N,String(Date.parse('2026-10-21T13:00:00.000Z')));assert.equal(day(m).adopts.N,'1');
  const adoptedAt=Number(day(m).adoptedAt.N);assert.ok(Number(m.store.get('ready#'+od).readyAt.N)>=adoptedAt,'a new proof after the adoption');
  const w=m.writes.slice(from),first=w.findIndex(x=>x.operation==='sendCommand'),promoteAt=w.findIndex(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od');
  assert.ok(first>=0&&first<promoteAt&&w[first].args.Parameters.checkMode[0]==='local','the new local readiness comes before the promotion');assert.equal(w.filter(x=>x.operation==='sendCommand').at(-1).args.Parameters.checkMode[0],'endToEnd')});
 await test('P1 with the day\'s starts spent (3), the proved OD is still adopted, not stopped',async()=>{const m=unheldOd({day:{starts:{N:'3'}}});const {child,from}=await adoptRun(m);assert.equal(child.status,'PASS');assert.equal(mode(m),'od-active');assert.equal(ops(m,'startInstances',from),0);assert.ok(!odStopRequested(m,from));assert.equal(day(m).starts.N,'3')});
 await test('P1 the address still naming the gone interface at the promotion: the promote-od child retries it (P0)',async()=>{const m=unheldOd();m.o.failures={Associate:[staleEniError(SPOT_ENI)]};const {child}=await adoptRun(m,{keepStale:true});
  assert.equal(child.status,'PASS',m.trace.slice(-6).join(','));assert.equal(calls(m,'Associate'),2);assert.equal(mode(m),'od-active')});
 for(const[label,make]of[
  ['no proof of OD',()=>{const m=unheldOd();m.store.delete('ready#'+od);return m}],
  // The host running since before the recorded start, so the start alone refuses the older proof.
  ['a proof before this start',()=>unheldOd({odLaunchAt:fixed-700000,ready:{readyAt:{N:String(fixed-660001)}}})],
  ['a proof before the host\'s LaunchTime',()=>unheldOd({odLaunchAt:fixed-400000})],
  ['a proof of another image',()=>unheldOd({ready:{sha:{S:'b'.repeat(40)}}})],
  ['a proof of another task definition',()=>unheldOd({ready:{taskDefinition:{S:TD.replace(':42',':41')}}})],
  ['an adoption already today',()=>unheldOd({day:{adopts:{N:'1'}}})],
  ['the database not available',()=>unheldOd({dbStatus:'stopping'})],
  ['less than 20 minutes to odDeadline',()=>unheldOd({day:{odDeadline:{N:String(fixed+1199999)}}})],
  ['no recorded start today',()=>{const m=unheldOd();delete m.store.get(dayKey).odStartedAt;return m}],
 ])await test('P1 no adoption, the stop as before: '+label,async()=>{const m=make();const {tick,child,from}=await adoptRun(m);assert.equal(tick.status,'PASS',m.trace.join(','));assert.equal(child,undefined);assert.ok(odStopRequested(m,from),'the tick asks for the stop');assert.ok(!m.trace.includes('BootstrapAdopt'))});
 await test('P1 exactly 20 minutes to odDeadline still adopts (the margin is inclusive)',async()=>{const m=unheldOd({day:{odDeadline:{N:String(fixed+1200000)}}});const t=await replay(guard,m,{trigger:'manual',scheduledTime:'manual-margin',intent:'reconcile'},1500,'tick');assert.equal(t.status,'PASS');assert.ok(adoptRequested(m))});
 for(const[label,at]of[['21:45 JST','2026-10-21T12:45:00.000Z'],['06:55 JST','2026-10-20T21:55:00.000Z'],['Saturday 12:00 JST','2026-10-24T03:00:00.000Z']])
  await test('P1 outside the prepare window ('+label+'): no adoption',async()=>{const m=unheldOdAt(at);
   const {child,from}=await adoptRun(m);assert.equal(child,undefined);assert.ok(odStopRequested(m,from))});
 await test('P1 21:41 with odDeadline 22:00: nothing is adopted (the window and the margin both refuse)',async()=>{const m=unheldOd();m.now=Date.parse('2026-10-21T12:41:00.000Z');m.store.get('ready#'+od).readyAt.N=String(m.now-420000);m.o.odLaunchAt=m.now-600000;const {child}=await adoptRun(m);assert.equal(child,undefined);assert.ok(!adoptRequested(m))});
 await test('P1 the adoption\'s new readiness fails: degraded again, adopts kept at 1, and the next tick stops OD instead of adopting',async()=>{const m=unheldOd({invocations:{OdReadinessRead:[hostFailure()]}});const {child,from}=await adoptRun(m);
  assert.equal(child.status,'FAIL');assert.equal(mode(m),'degraded');assert.equal(day(m).adopts.N,'1');assert.equal(day(m).starts.N,'2');assert.equal(ops(m,'startInstances',from),0);assert.ok(!m.writes.slice(from).some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od'));assert.ok(!m.store.has('lock#runtime'));
  m.now+=1800000;const next=await adoptRun(m);assert.equal(next.child,undefined);assert.ok(odStopRequested(m,next.from))});
 await test('P1 after a failed adoption with the starts spent: the stop, then no start',async()=>{const m=unheldOd({day:{starts:{N:'3'}},invocations:{OdReadinessRead:[hostFailure()]}});await adoptRun(m);m.now+=1800000;const next=await adoptRun(m);assert.ok(odStopRequested(m,next.from));
  m.o.odState='stopped';const prep=await replay(standby,m,guardPrepareAt('after-stop'),1500);assert.equal(prep.status,'FAIL');assert.equal(ops(m,'startInstances'),0);assert.equal(day(m).starts.N,'3')});
 // Not a readiness failure but the promotion: the retries of P0 exhausted on the adopted host. The run cannot tell a
 // transient promotion failure from a host that will not serve, so the next tick stops the host as after any failed
 // adoption; with the day's starts spent nothing starts it again. The known limit of P1 (README), held here.
 await test('P1 a promotion failure in the adoption with the starts spent: degraded, adopts kept at 1, the next tick stops OD and nothing starts it',async()=>{const m=unheldOd({day:{starts:{N:'3'}}});m.o.failures={Associate:Array.from({length:8},()=>staleEniError(SPOT_ENI))};
  const {child,from}=await adoptRun(m,{keepStale:true});assert.equal(child.status,'FAIL');assert.ok(calls(m,'Associate')>1,'the promotion retried');assert.equal(mode(m),'degraded');assert.equal(day(m).adopts.N,'1');assert.equal(day(m).starts.N,'3');assert.equal(ops(m,'startInstances',from),0);
  m.now+=1800000;const next=await adoptRun(m);assert.equal(next.child,undefined);assert.ok(odStopRequested(m,next.from));
  m.o.odState='stopped';const prep=await replay(standby,m,guardPrepareAt('after-promotion-stop'),1500);assert.equal(prep.status,'FAIL');assert.equal(ops(m,'startInstances'),0);assert.equal(day(m).starts.N,'3')});
 // #141: after that stop the address is unheld and the day's starts are spent. A new healthy, attested Spot of the group that
 // has moved the address to itself (ec-portfolio-spot-eip-promotion.service, once after InService) is recovered by the next
 // tick (RecoverObserved). One that has not moved it is promoted by the tick in place of the prepare the starts refuse
 // (promote_unheld_spot): the same PromotionPolicy, lease, stable snapshot and fence, and no start.
 const spentAfterFailedAdoption=unheldSpotSpentStarts;
 await test('#141 starts spent after a failed adoption: a new healthy Spot that took the address is recovered to spot-active by the next tick, with no start',async()=>{const m=await spentAfterFailedAdoption();m.o.holder=SPOT;
  const from=m.writes.length,t=await replay(guard,m,{trigger:'manual',scheduledTime:'manual-141-spot-holder',intent:'reconcile'},2000,'t141-holder');
  assert.equal(t.status,'PASS',m.trace.slice(-8).join(','));assert.ok(m.trace.includes('RecoverObserved'));assert.equal(mode(m),'spot-active');assert.equal(m.store.get('promotion').holder.S,SPOT);
  assert.equal(ops(m,'startInstances',from),0);assert.equal(day(m).starts.N,'3');assert.ok(!m.store.has('lock#runtime'))});
 // The trace is shared by every run on the fixture, so these read only the run under test.
 const tr=m=>m.trace.slice(m.t141??0);
 const tick141=(m,label,input={})=>(m.t141=m.trace.length,replay(guard,m,{trigger:'manual',scheduledTime:'manual-141-'+label,intent:'reconcile',...input},2000,'t141-'+label));
 const children141=(m,from)=>m.writes.slice(from).filter(x=>x.operation==='startExecution').map(x=>JSON.parse(x.args.Input));
 const associatesSince=(m,c0)=>m.calls.slice(c0).filter(x=>x.state==='Associate').length;
 const promotedUnheld=(m,t,from,c0,associates=1)=>{assert.equal(t.status,'PASS',tr(m).slice(-8).join(','));assert.ok(tr(m).includes('RecoverUnheld'));assert.ok(!tr(m).includes('RecoverObserved'));
  assert.equal(associatesSince(m,c0),associates);assert.equal(m.o.holder,SPOT);assert.equal(mode(m),'spot-active');assert.equal(m.store.get('promotion').holder.S,SPOT);
  assert.deepEqual(children141(m,from),[],'no prepare and no other child');assert.equal(ops(m,'startInstances',from),0);assert.equal(day(m).starts.N,'3');assert.ok(!m.store.has('lock#runtime'))};
 const preparedInstead=(m,t,from,c0)=>{assert.equal(t.status,'PASS',tr(m).slice(-8).join(','));assert.ok(!tr(m).includes('RecoverUnheld'));assert.equal(associatesSince(m,c0),0);assert.equal(m.o.holder,'');
  assert.deepEqual(children141(m,from).map(x=>x.action),['prepare'],'the prepare it asked for before');assert.equal(m.store.get('promotion')?.holder?.S===SPOT&&m.store.get('promotion').at.N>=String(m.now),false)};
 await test('#141 A: a new healthy, attested Spot that has not taken the address is promoted by the next tick, with the starts spent and no start',async()=>{const m=await spentAfterFailedAdoption();
  const from=m.writes.length,c0=m.calls.length,t=await tick141(m,'unheld');promotedUnheld(m,t,from,c0);assert.ok(tr(m).includes('UnheldSpotPolicy'));
  const associate=m.calls.slice(c0).find(x=>x.state==='Associate');assert.equal(associate.args.InstanceId,SPOT)});
 await test('#141 A: in spot-active an unheld address goes to the healthy, attested Spot instead of a prepare',async()=>{const m=await spentAfterFailedAdoption();m.store.get('mode').state.S='spot-active';day(m).starts.N='3';
  const from=m.writes.length,c0=m.calls.length,t=await tick141(m,'spot-active');promotedUnheld(m,t,from,c0)});
 const refused=[
  ['no attestation',m=>m.store.delete('ready#'+SPOT)],
  ['an expired attestation',m=>{m.store.get('ready#'+SPOT).validUntil.N=String(m.now-1)}],
  ['an attestation of another image',m=>{m.store.get('ready#'+SPOT).sha.S='0'.repeat(40)}],
  ['an attestation of another task definition',m=>{m.store.get('ready#'+SPOT).taskDefinition.S=TD.replace(':42',':41')}],
  ['an attestation of another instance',m=>{m.store.get('ready#'+SPOT).instanceId.S='i-0000000000000000b'}],
  ['an interruption notice recorded',m=>m.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},interruptionAt:{N:String(m.now-60000)}})],
  ['a terminating record',m=>m.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},terminatingAt:{N:String(m.now-60000)}})],
  ['a rebalance recommendation in the last 30 minutes',m=>m.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},rebalanceAt:{N:String(m.now-1799000)}})],
  ['a launch less than 60 s ago',m=>{m.o.spotLaunchAt=m.now-59000}],
  ['two promotions in the last 30 minutes',m=>m.store.set('promotion',{pk:{S:'promotion'},holder:{S:OD},target:{S:OD},at:{N:String(m.now-60000)},day:{S:'2026-10-21'},dayMoves:{N:'2'},times:{L:[{N:String(m.now-1700000)},{N:String(m.now-60000)}]}})],
  ['six promotions today',m=>m.store.set('promotion',{pk:{S:'promotion'},holder:{S:OD},target:{S:OD},at:{N:String(m.now-3600000)},day:{S:'2026-10-21'},dayMoves:{N:'6'},times:{L:[]}})],
  ['two healthy Spots in the group',m=>{m.o.spots=[SPOT,'i-0000000000000000b'];m.o.desired=2}],
  ['a Spot with another instance profile',m=>{m.o.badSpotProfile=true}],
  ['a Spot that is not running',m=>{m.o.spotState='stopping'}],
  ['a Spot still Pending in the group',m=>{m.o.spotNeverReady=true}],
 ];
 for(const[label,edit]of refused)await test('#141 A refuses '+label+': the tick asks for the prepare as before and moves nothing',async()=>{const m=await spentAfterFailedAdoption();edit(m);
  const from=m.writes.length,c0=m.calls.length,t=await tick141(m,label.replace(/[^a-z0-9]+/g,'-'));preparedInstead(m,t,from,c0)});
 await test('#141 A refuses outside the prepare window (21:40 JST and the weekend): nothing is promoted',async()=>{for(const at of ['2026-10-21T12:40:00.000Z','2026-10-24T03:00:00.000Z']){const m=await spentAfterFailedAdoption();m.now=Date.parse(at);
   m.store.get('ready#'+SPOT).validUntil.N=String(m.now+600000);m.o.spotLaunchAt=m.now-1800000;const key='day#'+new Date(m.now+32400000).toISOString().slice(0,10);if(key!==dayKey){m.store.set(key,{...day(m),pk:{S:key}})}
   const c0=m.calls.length,t=await tick141(m,'window-'+at.slice(0,10));assert.ok(!tr(m).includes('RecoverUnheld'),at);assert.equal(associatesSince(m,c0),0,at);assert.equal(m.o.holder,'',at);assert.notEqual(t.status,undefined)}});
 await test('#141 A refuses the Spot an interruption warning names: that event never promotes it',async()=>{const m=await spentAfterFailedAdoption();
  m.t141=m.trace.length;const c0=m.calls.length,t=await replay(guard,m,guardSignal(m,'EC2 Spot Instance Interruption Warning',SPOT),2000,'t141-notice');assert.ok(!tr(m).includes('RecoverUnheld'),tr(m).slice(-8).join(','));assert.equal(associatesSince(m,c0),0);assert.equal(m.o.holder,'');assert.notEqual(t.status,undefined)});
 await test('#141 A under maintenance: the run is not armed and writes nothing',async()=>{const m=await spentAfterFailedAdoption();m.store.set('maintenance',{pk:{S:'maintenance'}});
  const from=m.writes.length,t=await tick141(m,'maintenance');assert.equal(t.status,'FAIL');assert.ok(!tr(m).includes('UnheldSpot'));assert.equal(m.writes.length,from)});
 // Races with the Spot host's own promotion and with another holder, after the tick's decision and before its association.
 await test('#141 A race: the Spot host promotes itself after the decision; the run records it with no second association',async()=>{const m=await spentAfterFailedAdoption();m.o.midHook=async(state,x)=>{if(state==='ReReadTarget')x.o.holder=SPOT};
  const from=m.writes.length,c0=m.calls.length,t=await tick141(m,'self-before-stable');promotedUnheld(m,t,from,c0,0);assert.ok(tr(m).includes('AssociationNeeded'))});
 await test('#141 A race: the Spot host promotes itself between the stable read and the association; the association names the same Spot',async()=>{const m=await spentAfterFailedAdoption();m.o.midHook=async(state,x)=>{if(state==='FenceAssociate')x.o.holder=SPOT};
  const from=m.writes.length,c0=m.calls.length,t=await tick141(m,'self-before-associate');promotedUnheld(m,t,from,c0,1);assert.equal(m.calls.slice(c0).find(x=>x.state==='Associate').args.InstanceId,SPOT)});
 const OTHER_SPOT='i-0000000000000000b';
 for(const[label,take]of [['the On-Demand host',x=>{x.o.holder=OD}],['another Spot of the group, launched and promoted by itself',x=>{x.o.spots=[SPOT,OTHER_SPOT];x.o.desired=2;x.o.holder=OTHER_SPOT}]])await test('#141 A race: '+label+' holds the address by the stable read; the run releases with no move and no write',async()=>{const m=await spentAfterFailedAdoption();const holder=label.startsWith('the On')?OD:OTHER_SPOT;m.o.midHook=async(state,x)=>{if(state==='ReReadTarget')take(x)};
  const from=m.writes.length,c0=m.calls.length,t=await tick141(m,'taken-'+holder);assert.equal(t.status,'PASS',tr(m).slice(-8).join(','));assert.equal(associatesSince(m,c0),0);assert.equal(m.o.holder,holder);assert.equal(mode(m),'degraded');
  assert.deepEqual(m.writes.slice(from).filter(x=>x.key&&x.key!=='lock#runtime'&&!x.key.startsWith('run#')).map(x=>x.key),[],'only the lease and the run record');assert.ok(!m.store.has('lock#runtime'))});
 await test('#141 A race: an instance outside the group holds the address by the stable read; the snapshot gate fails closed with no move',async()=>{const m=await spentAfterFailedAdoption();m.o.midHook=async(state,x)=>{if(state==='ReReadTarget')x.o.holder=OTHER_SPOT};
  const c0=m.calls.length,t=await tick141(m,'taken-outside');assert.equal(t.status,'FAIL');assert.ok(tr(m).includes('StableSnapshotGate'));assert.ok(!tr(m).includes('StableTarget'));assert.equal(associatesSince(m,c0),0);assert.equal(m.o.holder,OTHER_SPOT);assert.equal(mode(m),'degraded');assert.ok(!m.store.has('lock#runtime'))});
 await test('#141 A race: an interruption notice recorded after the decision; the stable policy refuses, nothing moves and the mode is left as it was',async()=>{for(const state of ['degraded','spot-active']){const m=await spentAfterFailedAdoption();m.store.get('mode').state.S=state;
   m.o.midHook=async(st,x)=>{if(st==='ReReadTarget')x.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},interruptionAt:{N:String(x.now)}})};
   const c0=m.calls.length,t=await tick141(m,'notice-'+state);assert.equal(t.status,'FAIL');assert.equal(associatesSince(m,c0),0);assert.equal(m.o.holder,'');assert.equal(mode(m),state);assert.ok(!m.store.has('lock#runtime'))}});
 await test('#141 A static: the pre-lease policy is PromotionPolicy, just before the prepare it replaces, falling back to it; reads fail to Failure',()=>{const st=guard.States;
  assert.equal(st.UnheldSpotPolicy.Choices.length,1);assert.equal(st.UnheldSpotPolicy.Choices[0].Condition,st.PromotionPolicy.Choices[0].Condition);assert.equal(st.UnheldSpotPolicy.Choices[0].Next,'RecoverUnheld');assert.equal(st.UnheldSpotPolicy.Default,'BootstrapPrepare');
  const c=st.Reconcile.Choices,i=c.findIndex(x=>x.Next==='UnheldSpot');assert.equal(c[i+1].Next,'BootstrapPrepare');assert.equal(c.filter(x=>x.Next==='UnheldSpot').length,1);
  for(const n of ['ReadUnheldReady','ReadUnheldRecord','ReadUnheldPromotion'])assert.deepEqual(st[n].Catch.map(x=>x.Next),['Failure'],n);
  assert.equal(st.RecoverUnheld.Next,'PromotionPolicy');assert.deepEqual(st.StablePromotionPolicy.Choices.map(x=>x.Next),['AbortOdMode','Release','StableTarget']);assert.match(st.StablePromotionPolicy.Choices[1].Condition,/unheld-spot/);
  for(const name of ['day-open','ready-check','day-close','od-standby'])assert.ok(!JSON.stringify(readDoc(name)).includes('unheld-spot'),name)});
 await test('P1 a request that no longer qualifies (standby-hold) ends with no lease and no write',async()=>{const m=unheldOd({hold:true});const {tick,child,from}=await adoptRun(m);assert.equal(tick.status,'PASS');assert.equal(child.status,'PASS');assert.equal(m.trace.at(-1),'AdoptDeclined');
  assert.equal(m.writes.slice(from).filter(x=>x.key&&x.key!=='lock#runtime'&&!x.key.startsWith('run#')).length,0,'only the tick\'s own lease and run record');assert.equal(mode(m),'degraded');assert.equal(day(m).adopts,undefined)});
 await test('P1 an adoption request goes nowhere else: in od-active it is declined, never refreshed, failed back or stopped',async()=>{const m=unheldOd();m.store.get('mode').state.S='od-active';m.o.holder=od;delete m.o.staleEni;const r=await replay(standby,m,{trigger:'manual',scheduledTime:'manual-stale-adopt',action:'supervise',reason:'unheld-od-adopt'},1500);
  assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'AdoptDeclined');assert.equal(m.writes.length,0)});
 await test('P1 any other supervise in the adoptable state keeps the earlier stop',async()=>{const m=unheldOd();const r=await replay(standby,m,{trigger:'manual',scheduledTime:'manual-guard-signal',action:'supervise',reason:'guard-signal'},1500);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.odState,'stopped');assert.equal(day(m).adopts,undefined)});
 await test('P1 duplicate requests: a second adoption after the first is declined with no write',async()=>{const m=unheldOd();const first=await adoptRun(m);assert.equal(first.child.status,'PASS');const n=m.writes.length;
  const r=await replay(standby,m,{trigger:'manual',scheduledTime:'manual-dup-adopt',action:'supervise',reason:'unheld-od-adopt'},1500,'dup');assert.equal(r.status,'PASS');assert.equal(m.trace.at(-1),'AdoptDeclined');assert.equal(m.writes.length,n);assert.equal(day(m).adopts.N,'1')});
 await test('P1 duplicate requests racing past the gate: only one adoption commits, the other never writes nor degrades',async()=>{const m=unheldOd();const tick=await replay(guard,m,{trigger:'manual',scheduledTime:'manual-race-tick',intent:'reconcile'},1500,'tick');assert.equal(tick.status,'PASS');const input=JSON.parse(adoptRequested(m).args.Input);
  let inner;const hook=async(s,x)=>{if(s==='Bootstrap'&&!inner){inner={};x.o.midHook=async(s2,y)=>{if(s2==='ReadOdPromotion'&&!y.promoted){y.promoted=true;delete y.o.staleEni;await guardPromote(y)}};inner=await replay(standby,x,{...input,scheduledTime:input.scheduledTime+'-second'},3000,'second');x.o.midHook=undefined}};m.o.midHook=hook;
  const outer=await replay(standby,m,input,3000,'first');assert.equal(inner.status,'PASS');assert.equal(outer.status,'FAIL');assert.equal(day(m).adopts.N,'1');assert.equal(mode(m),'od-active','the losing run never marks degraded');assert.equal(m.writes.filter(x=>x.operation==='sendCommand'&&x.args.Parameters.checkMode[0]==='local').length,1)});
 await test('P1 the adoption count changed after the gate read: AdoptMode refuses atomically, nothing changes',async()=>{const m=unheldOd();await replay(guard,m,{trigger:'manual',scheduledTime:'manual-count-tick',intent:'reconcile'},1500,'tick');const input=JSON.parse(adoptRequested(m).args.Input);
  m.o.midHook=async(s,x)=>{if(s==='Bootstrap')x.store.get(dayKey).adopts={N:'1'}};const n=m.writes.length,r=await replay(standby,m,input,1500);assert.equal(r.status,'FAIL');assert.equal(mode(m),'degraded');assert.equal(day(m).adopts.N,'1');assert.equal(day(m).adoptedAt,undefined);assert.equal(ops(m,'sendCommand',n),0);assert.ok(!m.store.has('lock#runtime'))});
 await test('P1 a new start recorded after the gate read: AdoptMode refuses (odStartedAt binding)',async()=>{const m=unheldOd();await replay(guard,m,{trigger:'manual',scheduledTime:'manual-start-tick',intent:'reconcile'},1500,'tick');const input=JSON.parse(adoptRequested(m).args.Input);
  m.o.midHook=async(s,x)=>{if(s==='Bootstrap')x.store.get(dayKey).odStartedAt={N:String(x.now)}};const r=await replay(standby,m,input,1500);assert.equal(r.status,'FAIL');assert.equal(mode(m),'degraded');assert.equal(day(m).adopts,undefined)});
 await test('P1 a live foreign lease: the adoption waits, then ends with no write and the lease kept; an expired lease is taken over',async()=>{const m=unheldOd();await replay(guard,m,{trigger:'manual',scheduledTime:'manual-lease-tick',intent:'reconcile'},1500,'tick');const input=JSON.parse(adoptRequested(m).args.Input);foreignLease(m,3600000);const n=m.writes.length;
  const r=await replay(standby,m,input,1500);leaseBusy(r,m);assert.equal(m.writes.length,n);assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard');assert.equal(mode(m),'degraded');
  const s2=unheldOd();await replay(guard,s2,{trigger:'manual',scheduledTime:'manual-stale-tick',intent:'reconcile'},1500,'tick');const in2=JSON.parse(adoptRequested(s2).args.Input);foreignLease(s2,-1);s2.o.midHook=async(s,x)=>{if(s==='ReadOdPromotion'&&!x.promoted){x.promoted=true;delete x.o.staleEni;await guardPromote(x)}};const r2=await replay(standby,s2,in2,3000);assert.equal(r2.status,'PASS',s2.trace.slice(-5).join(','));assert.equal(mode(s2),'od-active')});
 await test('P1 day-close taking the mode during the adoption: the adoption ends without degrading the close',async()=>{const m=unheldOd();m.o.midHook=async(s,x)=>{if(s==='OdReadinessRead'&&!x.closed){x.closed=true;x.store.get('mode').state.S='day-close'}};const {child,from}=await adoptRun(m);
  assert.equal(child.status,'FAIL');assert.equal(mode(m),'day-close');assert.ok(!m.writes.slice(from).some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='promote-od'));assert.equal(ops(m,'startInstances',from),0)});
 await test('P1 orphan: an adoption inside its window is not cleaned up; past adoptedAt + the quiet time it is',async()=>{const at=(adoptedAgo)=>{const m=unheldOd({day:{odStartedAt:{N:String(fixed-18000000)},adoptedAt:{N:String(fixed-adoptedAgo)},adopts:{N:'1'}}});m.store.get('mode').state.S='failover-prep';return m};
  const inside=at(600000),r=await guardRun(inside,reconcile(inside,'orphan-inside'));assert.equal(r.status,'PASS');assert.ok(!inside.trace.includes('BootstrapOrphan'));assert.equal(mode(inside),'failover-prep');assert.equal(inside.writes.length,0);
  const past=at(QUIESCE),r2=await guardRun(past,reconcile(past,'orphan-past'));assert.equal(r2.status,'PASS',past.trace.join(','));assert.ok(past.trace.includes('OrphanDegraded'));assert.equal(mode(past),'degraded');
  const none=unheldOd({day:{odStartedAt:{N:String(fixed-18000000)}}});none.store.get('mode').state.S='failover-prep';await guardRun(none,reconcile(none,'orphan-none'));assert.equal(mode(none),'degraded','without an adoption the start alone decides, as before')});
 await test('P1 12-09 end to end: the retries exhaust, the next tick adopts the proved OD, and the day ends on it with one start',async()=>{const m=promoteOdChild({failures:Array.from({length:8},()=>staleEniError(SPOT_ENI))});m.o.odLaunchAt=fixed-280000;m.store.get('ready#'+od).readyAt.N=String(fixed-60000);const r=await promote(m,4000);assert.equal(r.status,'FAIL');assert.equal(mode(m),'degraded');
  m.now+=1800000;m.o.childNoChange=true;m.o.midHook=undefined;const {tick,child,from}=await adoptRun(m);assert.equal(tick.status,'PASS');assert.equal(child.status,'PASS',m.trace.slice(-6).join(','));assert.equal(mode(m),'od-active');assert.equal(m.o.holder,od);assert.equal(day(m).starts.N,'2');assert.equal(ops(m,'startInstances',from),0)});

 // starts<3 keeps OD after the day's starts are spent: no failback without a way back (P1-c is out of scope).
 await test('failback at day.starts=3: never selected, the OD proof is refreshed instead and no failback is written',async()=>{const m=failbackReady(3);const r=await replay(standby,m,failbackParentInput(),2000);assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(!m.trace.includes('SelectFailback'));assert.ok(m.trace.includes('FallbackOdRefresh'));assert.ok(!m.trace.includes('FailbackMode'));assert.equal(mode(m),'od-active');assert.equal(m.o.holder,od)});
 await test('failback at day.starts=2 (control): selected',async()=>{const m=failbackReady(2);await replay(standby,m,failbackParentInput(),2000);assert.ok(m.trace.includes('SelectFailback'))});
}
// #154: the Spot launch loop breaker. Replays use the real JST times of 2026-12-10 and 2026-12-09 on the fixture's day.
export const jst=hms=>Date.parse('2026-10-21T'+hms+'+09:00');
export const LAUNCH_DAY='day#2026-10-21',SPOT_B='i-00000000000000003';
export const launchDocs=()=>({guard:readDoc('origin-guard'),standby:readDoc('od-standby')});
// od-active on the On-Demand host (production arming). The day's OD deadline lies at 21:30.
export const odActiveAt=(at,{odStartedAt=jst('12:05:42'),starts=1,failbacks=0,day={},spots=[],desired=1,spotLaunchAt,...extra}={})=>{const md=fixture().store.get('mode');md.state.S='od-active';md.scope.S='production';delete md.armedUntil;
 return fixture({now:at,mode:md,odState:'running',odPublic:true,holder:OD,spots,desired,spotLaunchAt,day:{pk:{S:LAUNCH_DAY},odStartedAt:{N:String(odStartedAt)},odDeadline:{N:String(jst('21:30:00'))},starts:{N:String(starts)},failbacks:{N:String(failbacks)},...day},...extra})};
// An Auto Scaling launch event as EventBridge delivers it (scheduledTime is the event's time).
export const launchEvent=(at,ok,{id,abandon=false,instance=SPOT}={})=>({trigger:'event',scheduledTime:new Date(at).toISOString(),event:{id:id??'MOCK-launch-'+(ok?'ok-':'ng-')+at,source:'aws.autoscaling','detail-type':ok?'EC2 Instance Launch Successful':'EC2 Instance Launch Unsuccessful',time:new Date(at).toISOString(),
 detail:{AutoScalingGroupName:vars.asg_name,...(ok?{EC2InstanceId:instance,StatusCode:'InProgress'}:{StatusCode:'Failed',StatusMessage:abandon?'Lifecycle action was abandoned by hook':'We currently do not have sufficient t3a.medium capacity in the Availability Zone you requested.'})}}});
// The origin-guard run of one launch event, processed at processedAt (default 1.5 s after the event).
export const launchRun=(m,at,ok,{processedAt,doc,...opts}={})=>{m.now=processedAt??at+1500;return replay(doc??readDoc('origin-guard'),m,launchEvent(at,ok,opts),1500,'launch-'+at+'-'+(opts.id??''))};
// One tick: the origin-guard reconcile (its ObserveCandidate records firstInServiceAt) and the od-standby supervise it asks for.
export const supervisedTick=async(m,at,d=launchDocs())=>{m.now=at;const g=await replay(d.guard,m,{trigger:'manual',scheduledTime:'manual-tick-'+at,intent:'reconcile'},1500,'tick-'+at);const from=m.trace.length,n=m.writes.length;
 m.now=at+3800;const s=await replay(d.standby,m,{trigger:'manual',scheduledTime:'manual-supervise-'+at,action:'supervise'},3000,'supervise-'+at);return {g,s,trace:m.trace.slice(from),writes:m.writes.slice(n)}};
export const launchDay=m=>m.store.get(LAUNCH_DAY)??{};
export const scaledIn=x=>x.writes.some(w=>w.operation==='setDesiredCapacity'&&w.args.DesiredCapacity===0);
export const resumedSpot=x=>x.writes.some(w=>w.operation==='setDesiredCapacity'&&w.args.DesiredCapacity===1);
export const failedBack=x=>x.trace.includes('FailbackMode');
// 2026-12-10 12:05 interruption: five launch failures (12:08:39-12:10:13, middle three spaced evenly) and a success at 12:11:10.
export async function noon1210(d=launchDocs()){const m=odActiveAt(jst('12:08:00'),{spotLaunchAt:jst('12:09:40')});
 for(const t of ['12:08:39','12:09:02','12:09:25','12:09:49','12:10:13'])assert.equal((await launchRun(m,jst(t),false,{doc:d.guard})).status,'PASS',m.trace.join(','));
 m.o.spots=[SPOT];assert.equal((await launchRun(m,jst('12:11:10'),true,{doc:d.guard})).status,'PASS');const recorded=structuredClone(launchDay(m));
 const ticks={};for(const t of ['12:30:05','13:00:05','13:30:05'])ticks[t]=await supervisedTick(m,jst(t),d);return {m,recorded,ticks}}
// Real launch failures only (no success); the Auto Scaling group keeps trying.
// stepMs: every AWS call takes that long, so a run records later than its Supervision reads (the real tick drift).
export async function failuresOnly(d=launchDocs(),{times=['12:08:39','12:09:25','12:10:13'],ticks=['12:30:05','13:00:05','13:30:05'],abandon=false,stepMs=0,...opts}={}){const m=odActiveAt(jst('12:08:00'),opts);if(stepMs)withHook(m,async(s,x)=>{x.now+=stepMs});
 for(const t of times)assert.equal((await launchRun(m,jst(t),false,{doc:d.guard,abandon})).status,'PASS',m.trace.join(','));
 const out={};for(const t of ticks){out[t]=await supervisedTick(m,jst(t),d);if(resumedSpot(out[t]))m.o.spots=[]}return {m,ticks:out}}
// Three successful launches in the window, each Spot interrupted before it is used; protect: the third is healthy at the tick.
export async function churn(d=launchDocs(),{protect=false}={}){const m=odActiveAt(jst('12:08:00'),{odStartedAt:jst('11:00:00')});
 for(const[t,id]of [['12:10:00',SPOT_B],['12:15:00','i-00000000000000004'],['12:20:00',SPOT]]){m.o.spots=[id];assert.equal((await launchRun(m,jst(t),true,{doc:d.guard,instance:id})).status,'PASS')}
 m.o.spots=protect?[SPOT]:[];return {m,tick:await supervisedTick(m,jst('12:30:05'),d)}}
// A healthy Spot InService since firstInServiceAt while the day's counters ask for a cooldown (real failures in the window).
export const graceFixture=({inServiceFor,record={},day={},now=fixed,...extra})=>{return odActiveAt(now,{odStartedAt:now-1800000,spots:[SPOT],desired:1,spotLaunchAt:now-inServiceFor-60000,
 day:{launchWindowStart:{N:String(now-600000)},launchCount:{N:'4'},abandonCount:{N:'0'},launchFailures:{N:'3'},lastLaunchFailureAt:{N:String(now-300000)},launchSuccesses:{N:'1'},...day},
 instanceRecord:{pk:{S:'instance#'+SPOT},asg:{S:vars.asg_name},firstInServiceAt:{N:String(now-inServiceFor)},...record},...extra})};
export const superviseNow=(m,doc=readDoc('od-standby'),label='grace')=>replay(doc,m,{trigger:'manual',scheduledTime:'manual-'+label+'-'+m.now,action:'supervise'},3000,label);
// R1/R2 (#154): a launch that completes during a tick's cooldown decision. Three real failures since the last success
// (12:08:39-12:10:13); the replacement launched at 12:27 is still Pending when the 12:30 tick's origin-guard reads the group.
export async function racing(d=launchDocs(),opts={}){const m=odActiveAt(jst('12:08:00'),{spotLaunchAt:jst('12:27:00'),...opts});
 for(const t of ['12:08:39','12:09:25','12:10:13'])assert.equal((await launchRun(m,jst(t),false,{doc:d.guard})).status,'PASS',m.trace.join(','));
 m.o.spots=[SPOT];m.o.spotNeverReady=true;return m}
// The 12:30 tick in its two halves: origin-guard reads the group (Pending: ObserveCandidate records nothing), `between` runs,
// then the od-standby supervise reads it again and decides. `waiting` runs when that supervise reaches `at` (a Task). At its
// first lease attempt a lease held 15 s longer then makes it wait (BootstrapBusy, WaitLease), as it waits behind a launch run.
export async function racingTick(m,d=launchDocs(),{between,waiting,at='Bootstrap'}={}){m.now=jst('12:30:05');
 const g=await replay(d.guard,m,{trigger:'manual',scheduledTime:'manual-tick-race',intent:'reconcile'},1500,'tick-race');assert.equal(g.status,'PASS',m.trace.join(','));
 if(between)await between(m);let pending=!!waiting;
 withHook(m,async(s,x)=>{if(s===at&&pending){pending=false;const keep=x.now;await waiting(x);x.now=Math.max(keep,x.now);if(at==='Bootstrap')foreignLease(x,15000)}});
 const from=m.trace.length,n=m.writes.length;m.now=jst('12:30:08');
 const s=await replay(d.standby,m,{trigger:'manual',scheduledTime:'manual-supervise-race',action:'supervise'},3000,'supervise-race');
 return {s,m,trace:m.trace.slice(from),writes:m.writes.slice(n)}}
const interruption=async(x,d)=>{x.now=jst('12:30:10');assert.equal((await replay(d.guard,x,guardSignal(x,'EC2 Spot Instance Interruption Warning',SPOT),1500,'notice')).status,'PASS',x.trace.slice(-5).join(','))};
const succeeded=async(x,d)=>{x.o.spotNeverReady=false;assert.equal((await launchRun(x,jst('12:30:09'),true,{doc:d.guard})).status,'PASS',x.trace.slice(-5).join(','))};
// What changes while the cooldown run waits for the lease.
export const WAITING={
 'tallied':d=>x=>succeeded(x,d),
 'in-service':()=>async x=>{x.o.spotNeverReady=false},
 'tallied-interrupted':d=>async x=>{await succeeded(x,d);await interruption(x,d)},
 'interrupted':d=>async x=>{x.o.spotNeverReady=false;await interruption(x,d)},
 'hold':()=>async x=>{x.o.spotNeverReady=false;x.store.set('standby-hold',{pk:{S:'standby-hold'}})},
 'degraded':()=>async x=>{x.store.get('mode').state.S='degraded'},
 'failed-back':()=>async x=>{x.o.spotNeverReady=false;x.store.get('mode').state.S='spot-active';x.o.holder=SPOT;x.o.spotPublicIp='198.51.100.1'},
 'address-moved':()=>async x=>{x.o.holder=SPOT;x.o.spotPublicIp='198.51.100.1'},
 'fourth-failure':d=>async x=>{assert.equal((await launchRun(x,jst('12:30:09'),false,{doc:d.guard})).status,'PASS',x.trace.slice(-5).join(','))}};
export async function raceWhile(kind,d=launchDocs(),opts={}){const m=await racing(d);return racingTick(m,d,{waiting:WAITING[kind](d),...opts})}
// A healthy production Spot no tick has observed yet (no record, or `record` of signals only), launched `launchedFor` ms
// ago, while three real failures in the window ask for a cooldown.
export const unobserved=(launchedFor,{record,now=fixed,day={},...extra}={})=>{const m=odActiveAt(now,{odStartedAt:now-1800000,spots:[SPOT],desired:1,spotLaunchAt:now-launchedFor,
 day:{launchWindowStart:{N:String(now-launchedFor)},launchCount:{N:'4'},abandonCount:{N:'0'},launchFailures:{N:'3'},lastLaunchFailureAt:{N:String(now-launchedFor-60000)},...day},...extra});
 if(record)m.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},asg:{S:vars.asg_name},...record});return m};
async function launchCooldownTests(test){
 const day=launchDay,num=(m,k)=>launchDay(m)[k]?.N===undefined?undefined:Number(launchDay(m)[k].N);
 const noCool=(x,label)=>{assert.equal(x.s.status,'PASS',label+': '+x.trace.join(','));assert.ok(!x.trace.includes('CooldownPath'),label);assert.ok(!scaledIn(x),label)};
 // A. Replays of the production days.
 await test('#154 12-10 12:30 replay: five launch failures then a success keep the Spot, the 13:30 tick fails back to it, nothing is scaled in',async()=>{const{m,recorded,ticks}=await noon1210();
  assert.equal(recorded.launchCount.N,'6','launchCount keeps counting every launch, for observation');assert.equal(recorded.launchFailures.N,'0');assert.equal(recorded.launchFailureTimes.S,'');assert.equal(recorded.launchSuccesses.N,'1');
  assert.equal(Number(recorded.lastLaunchFailureAt.N),jst('12:10:13'));assert.equal(Number(recorded.launchFailuresSince.N),jst('12:11:10'));assert.equal(Number(recorded.lastLaunchEventAt.N),jst('12:11:10'));
  noCool(ticks['12:30:05'],'12:30');assert.equal(Number(m.store.get('instance#'+SPOT).firstInServiceAt.N),jst('12:30:05'));
  noCool(ticks['13:00:05'],'13:00');assert.ok(!ticks['13:00:05'].trace.includes('SelectFailback'),'odStartedAt + 60 minutes is 13:05:42');
  assert.ok(failedBack(ticks['13:30:05']),ticks['13:30:05'].trace.join(','));assert.equal(ticks['13:30:05'].s.status,'PASS');assert.equal(m.o.holder,SPOT);assert.equal(m.o.odState,'stopped');
  assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'),'the Spot is never scaled in')});
 await test('#154 12-10 15:00 replay: a failure, a success and a replacement after an interruption keep the Spot; the 15:30 tick fails back',async()=>{
  const m=odActiveAt(jst('14:00:00'),{desired:0,spotLaunchAt:jst('14:28:51'),day:{cooldownUntil:{N:String(jst('13:30:09'))},launchWindowStart:{N:String(jst('12:08:40'))},launchCount:{N:'6'},abandonCount:{N:'0'}}});
  const r0=await supervisedTick(m,jst('14:00:05'));assert.ok(resumedSpot(r0),'a cooldown written by the old code still resumes: '+r0.trace.join(','));assert.equal(day(m).launchFailures.N,'0');assert.ok(num(m,'launchFailuresSince')>=jst('14:00:08'));
  m.o.spots=[];assert.equal((await launchRun(m,jst('14:00:21'),false)).status,'PASS');assert.equal(day(m).launchFailures.N,'1');
  m.o.spots=[SPOT_B];await launchRun(m,jst('14:06:05'),true,{instance:SPOT_B});assert.equal(day(m).launchFailures.N,'0');
  // 14:26:34 interruption warning of that Spot; the group replaces it (launch 14:28:51, InService 14:33:20).
  m.o.spots=[SPOT];await launchRun(m,jst('14:33:20'),true);assert.equal(day(m).launchSuccesses.N,'2');assert.equal(day(m).launchCount.N,'3');
  m.now=jst('14:54:57');assert.equal((await guardRun(m,guardSignal(m,'EC2 Instance Rebalance Recommendation',SPOT),'rebalance')).status,'PASS');assert.equal(Number(m.store.get('instance#'+SPOT).rebalanceAt.N),jst('14:54:57'));
  const t1=await supervisedTick(m,jst('15:00:05'));noCool(t1,'15:00');assert.ok(!failedBack(t1),'the settle (15 minutes) and the rebalance (30 minutes) are not over');
  const t2=await supervisedTick(m,jst('15:30:05'));assert.ok(failedBack(t2),t2.trace.join(','));assert.equal(m.o.holder,SPOT)});
 await test('#154 12-10 17:00 replay: five failures between two successes keep the Spot; the 17:30 tick fails back',async()=>{
  const m=odActiveAt(jst('16:30:00'),{desired:0,spotLaunchAt:jst('16:41:55'),day:{cooldownUntil:{N:String(jst('16:00:09'))},launchWindowStart:{N:String(jst('14:00:08'))},launchCount:{N:'3'},abandonCount:{N:'0'}}});
  assert.ok(resumedSpot(await supervisedTick(m,jst('16:30:05'))));
  m.o.spots=[SPOT_B];await launchRun(m,jst('16:35:15'),true,{instance:SPOT_B});
  // 16:38:29 interruption warning of that Spot; five replacement launches fail (16:41:12-16:41:54).
  m.o.spots=[];for(const t of ['16:41:12','16:41:22','16:41:33','16:41:43','16:41:54'])await launchRun(m,jst(t),false);assert.equal(day(m).launchFailures.N,'5');
  m.o.spots=[SPOT];await launchRun(m,jst('16:46:57'),true);assert.equal(day(m).launchFailures.N,'0');assert.equal(day(m).launchSuccesses.N,'2');assert.equal(day(m).launchCount.N,'7');
  const t1=await supervisedTick(m,jst('17:00:05'));noCool(t1,'17:00');const t2=await supervisedTick(m,jst('17:30:05'));assert.ok(failedBack(t2),t2.trace.join(','));assert.equal(m.o.holder,SPOT)});
 await test('#154 12-09 replay: three failures then a success at starts=3 neither cool the Spot down nor resume it nor fail back (the Spot is left to day-close)',async()=>{
  const m=odActiveAt(jst('13:23:00'),{odStartedAt:jst('13:21:50'),starts:3,spotLaunchAt:jst('13:24:25')});
  for(const t of ['13:24:01','13:24:12','13:24:22'])await launchRun(m,jst(t),false);assert.equal(day(m).launchFailures.N,'3');
  m.o.spots=[SPOT];await launchRun(m,jst('13:24:32'),true);assert.equal(day(m).launchFailures.N,'0');
  for(const t of ['13:30:05','14:00:05','14:30:05','15:00:05','15:30:05']){const x=await supervisedTick(m,jst(t));noCool(x,t);assert.ok(!x.trace.includes('ResumePath')&&!x.trace.includes('SelectFailback'),t)}
  assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'));assert.equal(m.o.holder,OD)});
 // A. Counting.
 await test('#154 real launch failures only: the first tick cools down; D3 resumes at the first tick 60 minutes after the last failure (13:30, not 14:00)',async()=>{const{m,ticks}=await failuresOnly();
  assert.ok(scaledIn(ticks['12:30:05']),ticks['12:30:05'].trace.join(','));
  assert.ok(!resumedSpot(ticks['13:00:05'])&&!scaledIn(ticks['13:00:05'])&&!ticks['13:00:05'].trace.includes('ResumePath'),'13:00 is inside 12:10:13 + 60 minutes');assert.ok(resumedSpot(ticks['13:30:05']),ticks['13:30:05'].trace.join(','));
  assert.equal(day(m).cooldownUntil.N,'0');assert.equal(day(m).launchFailures.N,'0');assert.equal(day(m).launchFailureTimes.S,'')});
 await test('#154 D3: cooldownUntil is the last real failure + 60 minutes, whatever the tick that records it',async()=>{const{m}=await failuresOnly(undefined,{ticks:['12:30:05']});assert.equal(num(m,'cooldownUntil'),jst('12:10:13')+3600000)});
 await test('#154 D3: with 200 ms per AWS call (the drift that made 60 minutes 90), the cooldown still ends at the 13:30 tick',async()=>{const{ticks}=await failuresOnly(undefined,{ticks:['12:30:05','13:00:05','13:30:05'],stepMs:200});assert.ok(scaledIn(ticks['12:30:05']));assert.ok(!resumedSpot(ticks['13:00:05']));assert.ok(resumedSpot(ticks['13:30:05']),ticks['13:30:05'].trace.join(','))});
 await test('#154 a success resets the failures: two, a success, two more is no cooldown; the third after the success is',async()=>{const m=odActiveAt(jst('12:08:00'));
  for(const[t,ok]of [['12:08:39',false],['12:08:50',false],['12:09:10',true],['12:09:30',false],['12:09:40',false]]){m.o.spots=ok?[SPOT_B]:[];await launchRun(m,jst(t),ok,{instance:SPOT_B})}
  assert.equal(day(m).launchFailures.N,'2');noCool(await supervisedTick(m,jst('12:30:05')),'two failures after the success');
  await launchRun(m,jst('12:31:00'),false);assert.equal(day(m).launchFailures.N,'3');const x=await supervisedTick(m,jst('13:00:05'));assert.ok(scaledIn(x),x.trace.join(','))});
 await test('#154 a redelivered launch event (same id) is refused by its run# item and counts nothing twice',async()=>{const m=odActiveAt(jst('12:08:00'));
  await launchRun(m,jst('12:08:39'),false,{id:'MOCK-dup-fail'});const before=structuredClone(day(m)),n=m.writes.length;
  const r=await launchRun(m,jst('12:08:39'),false,{id:'MOCK-dup-fail',processedAt:jst('12:08:45')});assert.equal(r.status,'FAIL');assert.deepEqual(day(m),before);assert.equal(m.writes.length,n);
  m.o.spots=[SPOT];await launchRun(m,jst('12:09:00'),true,{id:'MOCK-dup-ok'});await launchRun(m,jst('12:09:00'),true,{id:'MOCK-dup-ok',processedAt:jst('12:09:09')});assert.equal(day(m).launchSuccesses.N,'1');assert.equal(day(m).launchCount.N,'2')});
 await test('#154 out of order: a failure older than a recorded success is not counted; a success older than a recorded failure does not reset it',async()=>{
  const a=odActiveAt(jst('12:08:00'));await launchRun(a,jst('12:09:00'),true,{processedAt:jst('12:09:05')});await launchRun(a,jst('12:08:55'),false,{processedAt:jst('12:09:10')});
  assert.equal(day(a).launchFailures.N,'0');assert.equal(Number(day(a).lastLaunchFailureAt.N),jst('12:08:55'),'the failure is still the latest failure seen');
  const b=odActiveAt(jst('12:08:00'));await launchRun(b,jst('12:09:00'),false,{processedAt:jst('12:09:05')});await launchRun(b,jst('12:08:55'),true,{processedAt:jst('12:09:10')});
  assert.equal(day(b).launchFailures.N,'1');assert.equal(day(b).launchFailureTimes.S,String(jst('12:09:00')));assert.equal(Number(day(b).launchFailuresSince.N),jst('12:08:55'))});
 await test('#154 out of order: F(1) F(4) S(3) F(2) processed in that order leaves exactly the one failure after the success',async()=>{const m=odActiveAt(jst('12:08:00')),at=s=>jst('12:10:0'+s);let p=jst('12:10:10');
  for(const[s,ok]of [[1,false],[4,false],[3,true],[2,false]])await launchRun(m,at(s),ok,{processedAt:p+=1000});
  assert.equal(day(m).launchFailures.N,'1');assert.equal(day(m).launchFailureTimes.S,String(at(4)));assert.equal(Number(day(m).launchFailuresSince.N),at(3));assert.equal(Number(day(m).lastLaunchFailureAt.N),at(4));assert.equal(Number(day(m).lastLaunchEventAt.N),at(4))});
 await test('#154 an event time ahead of the run is capped at the run time',async()=>{const m=odActiveAt(jst('12:08:00'));await launchRun(m,jst('12:09:30'),false,{processedAt:jst('12:09:00')});
  assert.equal(Number(day(m).lastLaunchEventAt.N),jst('12:09:00'));assert.equal(day(m).launchFailureTimes.S,String(jst('12:09:00')))});
 await test('#154 failures of an expired window are dropped with the window; launchCount and abandonCount restart as before',async()=>{
  const m=odActiveAt(jst('13:20:00'),{day:{launchWindowStart:{N:String(jst('12:08:40'))},launchCount:{N:'9'},abandonCount:{N:'1'},launchFailures:{N:'2'},launchFailureTimes:{S:jst('12:09:00')+','+jst('12:10:00')},launchSuccesses:{N:'2'}}});
  await launchRun(m,jst('13:20:00'),false);assert.equal(day(m).launchFailures.N,'1');assert.equal(day(m).launchCount.N,'1');assert.equal(day(m).abandonCount.N,'0');assert.equal(day(m).launchSuccesses.N,'0');assert.equal(Number(day(m).launchWindowStart.N),jst('13:20:01.500'))});
 await test('#154 the failure times keep the newest ten (launchFailures is exact up to ten)',async()=>{const m=odActiveAt(jst('12:08:00'));for(let i=0;i<12;i++)await launchRun(m,jst('12:09:00')+i*10000,false);
  assert.equal(day(m).launchFailures.N,'10');assert.deepEqual(day(m).launchFailureTimes.S.split(',').map(Number),Array.from({length:10},(_,i)=>jst('12:09:00')+(i+2)*10000))});
 // A. Churn and abandon.
 await test('#154 churn: three successes in the window with no Spot to keep cool down; the cooldown ends 60 minutes after the last launch event',async()=>{const{m,tick}=await churn();assert.ok(scaledIn(tick),tick.trace.join(','));assert.equal(num(m,'cooldownUntil'),jst('12:20:00')+3600000)});
 await test('#154 churn with the third Spot healthy in its grace: no cooldown, SelectFailback is still evaluated',async()=>{const{tick}=await churn(undefined,{protect:true});noCool(tick,'protected');assert.ok(tick.trace.includes('SelectFailback'),tick.trace.join(','))});
 await test('#154 two abandoned launches cool down as before; the cooldown ends 60 minutes after the last of them',async()=>{const{m,ticks}=await failuresOnly(undefined,{times:['12:08:39','12:09:25'],ticks:['12:30:05'],abandon:true});
  assert.equal(day(m).abandonCount.N,'2');assert.equal(day(m).launchFailures.N,'2');assert.ok(scaledIn(ticks['12:30:05']));assert.equal(num(m,'cooldownUntil'),jst('12:09:25')+3600000)});
 // B. Readiness grace.
 await test('#154 grace: a healthy Spot InService for 49:59 is kept and SelectFailback is evaluated; at 50:00 the cooldown takes it',async()=>{
  const kept=graceFixture({inServiceFor:2999999}),r=await superviseNow(kept);assert.equal(r.status,'PASS',kept.trace.join(','));assert.ok(!kept.trace.includes('CooldownPath'));assert.ok(kept.trace.includes('FallbackOdRefresh'),'odStartedAt + 60 minutes is not over: no failback yet, no wait either');assert.ok(!kept.writes.some(x=>x.operation==='setDesiredCapacity'));
  const gone=graceFixture({inServiceFor:3000000}),r2=await superviseNow(gone);assert.equal(r2.status,'PASS',gone.trace.join(','));assert.equal(gone.o.desired,0,'no endless grace')});
 await test('#154 grace: inside it the normal failback path runs at once when its conditions hold',async()=>{const m=graceFixture({inServiceFor:960000,odStartedAt:fixed-3600001});const r=await superviseNow(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.ok(m.trace.includes('FailbackMode'));assert.equal(m.o.holder,SPOT)});
 for(const[label,over]of [
  ['an interruption notice',{record:{interruptionAt:{N:String(fixed-60000)}}}],
  ['a terminating notice',{record:{terminatingAt:{N:String(fixed-60000)}}}],
  ['a rebalance under 30 minutes old',{record:{rebalanceAt:{N:String(fixed-1800000)}}}],
  ['starts=3',{starts:3}],['failbacks=2',{failbacks:2}],['an active failbackBanUntil',{day:{failbackBanUntil:{N:String(fixed+1)}}}],['the standby hold',{hold:true}],
  ['a foreign instance profile',{badSpotProfile:true}],['after 21:00',{now:jst('21:00:00')}]])
  await test('#154 grace does not protect a Spot with '+label,async()=>{const m=graceFixture({inServiceFor:1200000,...over});if(over.record&&'firstInServiceAt' in over.record)delete m.store.get('instance#'+SPOT).firstInServiceAt;
   const r=await superviseNow(m);assert.ok(m.trace.includes('CooldownPath'),m.trace.join(','));if(label==='a foreign instance profile')assert.equal(r.status,'FAIL','CooldownReIpGate still refuses a foreign host');else assert.equal(m.o.desired,0)});
 await test('#154 grace with a rebalance just over 30 minutes old still protects',async()=>{const m=graceFixture({inServiceFor:1200000,record:{rebalanceAt:{N:String(fixed-1800001)}}});await superviseNow(m);assert.ok(!m.trace.includes('CooldownPath'),m.trace.join(','))});
 await test('#154 readiness failure is not hidden: the failback fails, failbackBanUntil is set, and the Spot is no longer protected',async()=>{
  const m=graceFixture({inServiceFor:960000,odStartedAt:fixed-3600001,commandFailAt:['FailbackE2e']});const r=await superviseNow(m);assert.equal(r.status,'FAIL');assert.equal(m.o.holder,OD);assert.ok(num(m,'failbackBanUntil')>fixed);
  m.store.get('mode').state.S='od-active';m.now=fixed+1800000;m.o.commandFailAt=[];const from=m.trace.length;await superviseNow(m,undefined,'after-ban');const after=m.trace.slice(from);assert.ok(after.includes('CooldownPath'),after.join(','));assert.equal(m.o.desired,0,'the ban ends the protection: the cooldown applies')});
 // C. No resume when a failback is impossible.
 for(const[label,opts,resume]of [['starts=3',{starts:3},false],['failbacks=2',{failbacks:2},false],['failbacks=1 (control)',{failbacks:1},true],
  ['an active failbackBanUntil',{day:{failbackBanUntil:{N:String(jst('15:00:00'))}}},false]])
  await test('#154 no ResumeSpot when a failback is impossible: '+label,async()=>{const{m,ticks}=await failuresOnly(undefined,{ticks:['12:30:05','13:30:05','14:00:05','14:30:05'],...opts});
   assert.ok(scaledIn(ticks['12:30:05']),ticks['12:30:05'].trace.join(','));const any=Object.values(ticks).some(resumedSpot);assert.equal(any,resume,label);if(!resume)assert.ok(num(m,'cooldownUntil')>0,'the cooldown stays until day-close')});
 await test('#154 the ban passing lets the cooldown resume at a later tick',async()=>{const{ticks}=await failuresOnly(undefined,{ticks:['12:30:05','13:30:05','15:00:05'],day:{failbackBanUntil:{N:String(jst('14:00:00'))}}});
  assert.ok(!resumedSpot(ticks['13:30:05']));assert.ok(resumedSpot(ticks['15:00:05']))});
 // D3 boundary: the Supervision evaluates now >= cooldownUntil.
 for(const[label,delta,resume]of [['equal',0,true],['1 ms short',1,false]])await test('#154 D3 boundary: cooldownUntil '+label,async()=>{const m=odActiveAt(fixed,{desired:0,day:{cooldownUntil:{N:String(fixed+delta)}}});const r=await superviseNow(m,undefined,'boundary');assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.trace.includes('ResumePath'),resume);assert.equal(m.o.desired,resume?1:0)});
 await test('#154 ResetCooldown clears the failures and successes and moves launchFailuresSince to the resume',async()=>{const m=odActiveAt(fixed,{desired:0,day:{cooldownUntil:{N:String(fixed-1)},launchWindowStart:{N:String(fixed-1000)},launchFailures:{N:'5'},launchFailureTimes:{S:'1,2,3,4,5'},launchSuccesses:{N:'3'},launchFailuresSince:{N:'7'}}});await superviseNow(m);
  assert.equal(day(m).launchFailures.N,'0');assert.equal(day(m).launchSuccesses.N,'0');assert.equal(day(m).launchFailureTimes.S,'');assert.equal(num(m,'launchFailuresSince'),fixed);assert.equal(num(m,'launchWindowStart'),fixed);
  const late=await launchRun(m,fixed-30000,false,{processedAt:fixed+10000});assert.equal(late.status,'PASS');assert.equal(day(m).launchFailures.N,'0','a failure from before the resume is not counted')});
 // Compatibility with a day item written by the current code.
 await test('#154 compatibility: an old day item with launchCount=6 alone does not cool down',async()=>{const m=odActiveAt(fixed,{spots:[SPOT],day:{launchWindowStart:{N:String(fixed-600000)},launchCount:{N:'6'},abandonCount:{N:'0'}}});const r=await superviseNow(m);assert.equal(r.status,'PASS');assert.ok(!m.trace.includes('CooldownPath'));assert.equal(m.o.desired,1)});
 await test('#154 compatibility: an old day item with abandonCount=2 cools down as before (now + 60 minutes, no failure time recorded)',async()=>{const m=odActiveAt(fixed,{day:{launchWindowStart:{N:String(fixed-600000)},launchCount:{N:'2'},abandonCount:{N:'2'}}});await superviseNow(m);assert.equal(m.o.desired,0);assert.equal(num(m,'cooldownUntil'),fixed+3600000)});
 await test('#154 compatibility: the first event on an old item counts from zero and keeps launchCount',async()=>{const m=odActiveAt(fixed-1000,{day:{launchWindowStart:{N:String(fixed-600000)},launchCount:{N:'6'},abandonCount:{N:'0'}}});await launchRun(m,fixed,false);
  assert.equal(day(m).launchCount.N,'7');assert.equal(day(m).launchFailures.N,'1');assert.equal(day(m).launchSuccesses.N,'0');assert.equal(num(m,'lastLaunchFailureAt'),fixed)});
 // Holder and lease.
 await test('#154 the cooldown never runs outside od-active: a Spot serving the address is never scaled in',async()=>{const md=fixture().store.get('mode');md.state.S='spot-active';md.scope.S='production';delete md.armedUntil;const m=fixture({mode:md,holder:SPOT,spots:[SPOT],desired:1,day:{pk:{S:LAUNCH_DAY},launchWindowStart:{N:String(fixed-600000)},launchFailures:{N:'5'},launchSuccesses:{N:'4'},abandonCount:{N:'3'}}});
  await superviseNow(m);assert.ok(!m.trace.includes('CooldownPath'));assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'))});
 await test('#154 a live foreign lease: the cooldown writes nothing and the lease is kept',async()=>{const m=graceFixture({inServiceFor:3000000});foreignLease(m,3600000);const r=await superviseNow(m);assert.equal(r.status,'FAIL');assert.ok(!m.writes.some(x=>x.operation==='setDesiredCapacity'));assert.equal(m.store.get('lock#runtime').owner.S.split(':').pop(),'guard')});
 await test('#154 the launch tally writes only the day item under the lease, and the new read is read only',async()=>{const g=readDoc('origin-guard').States,o=readDoc('od-standby').States;
  assert.equal(g.LaunchTally.Type,'Pass');assert.equal(g.ReadLaunchDay.Next,'LaunchTally');assert.equal(g.LaunchTally.Next,'RecordLaunchDay');const up=g.RecordLaunchDay.Arguments.TransactItems.at(-1).Update;assert.equal(up.Key.pk.S,'{% $dayKey %}');assert.ok(g.RecordLaunchDay.Arguments.TransactItems.some(x=>x.Update?.Key.pk.S==='lock#runtime'));
  assert.equal(o.ReadCandidateRecord.Resource,'arn:aws:states:::dynamodb:getItem');assert.equal(o.ReadHold.Next,'ReadCandidateRecord');assert.equal(o.ReadCandidateRecord.Next,'ActionChoice')});
 // R1/R2: a launch completing during a tick's cooldown decision (pre-merge finding, 2026-12-10).
 const superseded=(x,label)=>{assert.equal(x.s.status,'PASS',label+': '+x.trace.join(','));assert.equal(x.trace.at(-1),'CooldownSuperseded',label);assert.ok(x.trace.includes('CooldownPath')&&x.trace.includes('CooldownRecheck'),label);
  assert.ok(!scaledIn(x),label);assert.equal(day(x.m).cooldownUntil,undefined,label);assert.ok(!x.m.store.has('lock#runtime'),'the lease is released: '+label)};
 const refused=(x,label)=>{assert.equal(x.s.status,'FAIL',label+': '+x.trace.join(','));assert.ok(!scaledIn(x),label);assert.equal(day(x.m).cooldownUntil,undefined,label);assert.ok(!x.m.store.has('lock#runtime'),'the lease is released: '+label)};
 await test('#154 R0: a Spot InService before the tick is observed by origin-guard and kept by its grace',async()=>{const m=await racing();m.o.spotNeverReady=false;const x=await racingTick(m);noCool(x,'R0');assert.equal(Number(m.store.get('instance#'+SPOT).firstInServiceAt.N),jst('12:30:05'))});
 await test('#154 R1: InService between the guard read and the Supervision read, no record yet: kept from its LaunchTime; the next tick observes it and the 13:30 tick fails back',async()=>{
  const m=await racing(),x=await racingTick(m,undefined,{between:x=>{x.o.spotNeverReady=false}});noCool(x,'R1');assert.equal(m.store.get('instance#'+SPOT),undefined,'not observed by this tick');
  const t1=await supervisedTick(m,jst('13:00:05'));noCool(t1,'13:00');assert.equal(Number(m.store.get('instance#'+SPOT).firstInServiceAt.N),jst('13:00:05'));
  const t2=await supervisedTick(m,jst('13:30:05'));assert.ok(failedBack(t2),t2.trace.join(','));assert.equal(m.o.holder,SPOT);assert.ok(!m.writes.some(w=>w.operation==='setDesiredCapacity'))});
 await test('#154 R2: the success tallied while the cooldown waits for the lease: CooldownRecheck supersedes it, nothing is written, the lease is released',async()=>{
  const x=await raceWhile('tallied');assert.ok(x.trace.includes('BootstrapBusy')&&x.trace.includes('WaitLease'),'it waited for the lease');superseded(x,'R2');assert.equal(day(x.m).launchFailures.N,'0');assert.equal(x.m.o.desired,1)});
 await test('#154 R2: the Spot InService during the wait, its success not delivered yet: kept from its LaunchTime by the recheck',async()=>{const x=await raceWhile('in-service');superseded(x,'in service');assert.equal(day(x.m).launchFailures.N,'3')});
 await test('#154 R2: the success tallied during the wait for a Spot interrupted since: superseded by the day read under the lease',async()=>{const x=await raceWhile('tallied-interrupted');assert.ok(x.m.store.get('instance#'+SPOT).interruptionAt);superseded(x,'tallied, interrupted')});
 await test('#154 the mode moved during the wait (a failback took the address to the Spot): superseded, nothing written',async()=>{const x=await raceWhile('failed-back');superseded(x,'failed back');assert.equal(x.m.o.holder,SPOT)});
 await test('#154 the mode left od-active during the wait, the Spot still Pending: superseded by the mode read under the lease',async()=>{const x=await raceWhile('degraded');superseded(x,'degraded')});
 await test('#154 the address moved to the Spot during the wait, the mode unchanged: CooldownReIpGate still refuses; nothing written, the lease released',async()=>{const x=await raceWhile('address-moved');refused(x,'address moved');assert.ok(x.trace.includes('CooldownReIpGate'))});
 await test('#154 the standby hold set during the wait: the Spot is not kept, the cooldown applies on the reads under the lease',async()=>{const x=await raceWhile('hold');assert.equal(x.s.status,'PASS',x.trace.join(','));assert.ok(scaledIn(x));assert.equal(num(x.m,'cooldownUntil'),jst('12:10:13')+3600000)});
 await test('#154 an interruption notice recorded during the wait: the Spot is not kept, the cooldown applies',async()=>{const x=await raceWhile('interrupted');assert.ok(x.m.store.get('instance#'+SPOT).interruptionAt);assert.equal(x.s.status,'PASS',x.trace.join(','));assert.ok(scaledIn(x))});
 await test('#154 a fourth failure tallied during the wait: the cooldown ends 60 minutes after it (the day read under the lease)',async()=>{const x=await raceWhile('fourth-failure');assert.ok(scaledIn(x),x.trace.join(','));assert.equal(day(x.m).launchFailures.N,'4');assert.equal(num(x.m,'cooldownUntil'),jst('12:30:09')+3600000)});
 await test('#154 after the reads under the lease (residual): a Spot InService then is still scaled in, with the cooldown those reads justify; a launch tally cannot change the day under the lease',async()=>{
  let tally;const m=await racing(),x=await racingTick(m,undefined,{at:'RecordCooldown',waiting:async x=>{x.o.spotNeverReady=false;const keep=x.now;tally=await launchRun(x,jst('12:30:09'),true);x.now=keep}});
  // The mock does not interleave runs: the tally gives up at BootstrapBusy here, where it waits for the release in AWS.
  assert.equal(tally.status,'FAIL');assert.ok(m.trace.includes('BootstrapBusy'));assert.equal(day(m).launchFailures.N,'3');assert.equal(x.s.status,'PASS',x.trace.join(','));assert.ok(scaledIn(x));assert.equal(num(m,'cooldownUntil'),jst('12:10:13')+3600000)});
 await test('#154 a candidate read error before the lease fails the run: it is never read as a missing record, nothing is written',async()=>{
  const m=unobserved(1200000);m.o.failAt='ReadCandidateRecord';const r=await superviseNow(m);assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes('Bootstrap'));assert.ok(!m.writes.some(w=>w.operation==='setDesiredCapacity'||w.operation.startsWith('ddb:')));assert.ok(!m.store.has('lock#runtime'))});
 await test('#154 a candidate read error under the lease fails the run: nothing is written and the lease is released',async()=>{const m=await racing();m.o.failAt='ReadCooldownRecord';const x=await racingTick(m);refused(x,'read error');assert.ok(x.trace.includes('ReadCooldownRecord'))});
 await test('#154 a Spot no tick observes is kept from its LaunchTime, never longer: 49:59 kept, 50:00 cooled down',async()=>{
  const kept=unobserved(2999999);await superviseNow(kept);assert.ok(!kept.trace.includes('CooldownPath'),kept.trace.join(','));assert.equal(kept.o.desired,1);
  const gone=unobserved(3000000),r=await superviseNow(gone);assert.equal(r.status,'PASS',gone.trace.join(','));assert.equal(gone.o.desired,0,'no endless deferral')});
 await test('#154 the record persistently missing: supervise runs that never see it observed keep the Spot only until LaunchTime + 50 minutes',async()=>{const at=fixed-3000000,m=unobserved(0,{now:at});
  for(const[after,cool]of [[1200000,false],[2999999,false],[3000000,true]]){m.now=at+after;const from=m.trace.length;await superviseNow(m,undefined,'missing-'+after);assert.equal(m.trace.slice(from).includes('CooldownPath'),cool,String(after))}
  assert.equal(m.store.get('instance#'+SPOT),undefined);assert.equal(m.o.desired,0)});
 for(const[label,record,kept,launchedFor=1200000]of [['an interruption notice',{interruptionAt:{N:String(fixed-60000)}},false],['a terminating notice',{terminatingAt:{N:String(fixed-60000)}},false],
  ['a rebalance under 30 minutes old',{rebalanceAt:{N:String(fixed-1800000)}},false],['a rebalance over 30 minutes old',{rebalanceAt:{N:String(fixed-1800001)}},true,2400000]])
  await test('#154 a Spot with a record of signals only (no firstInServiceAt) and '+label+(kept?' is kept':' is not kept'),async()=>{const m=unobserved(launchedFor,{record});await superviseNow(m);assert.equal(m.trace.includes('CooldownPath'),!kept,m.trace.join(','))});
 for(const[label,over]of [['two healthy Spots',{spots:[SPOT,SPOT_B]}],['a foreign instance profile',{badSpotProfile:true}],['starts=3',{starts:3}],['the standby hold',{hold:true}],['after 21:00',{now:jst('21:00:00')}]])
  await test('#154 a missing record alone protects nothing: '+label,async()=>{const m=unobserved(1200000,over);await superviseNow(m);assert.ok(m.trace.includes('CooldownPath'),m.trace.join(','))});
 await test('#154 recheck static: the same condition on reads under the lease only; a superseded run releases its own lease and writes nothing else',async()=>{const o=readDoc('od-standby').States;
  const due=o.Supervision.Choices.find(c=>c.Next==='CooldownPath').Condition,again=o.CooldownRecheck.Choices[0].Condition,fresh={mode:'coolMode',day:'coolDay',hold:'coolHold',group:'coolGroup',instances:'coolInstances',candidateRecord:'coolRecord'};
  assert.equal(again,due.replace(/\$(mode|day|hold|group|instances|candidateRecord)\b/g,(_,v)=>'$'+fresh[v]));assert.doesNotMatch(again,/\$(mode|day|hold|group|instances|candidateRecord)\b/);
  assert.equal(o.CooldownRecheck.Choices.length,1);assert.equal(o.CooldownRecheck.Choices[0].Next,'CooldownReIpGate');assert.equal(o.CooldownRecheck.Default,'ReleaseCooldownSuperseded');
  assert.deepEqual(o.ReleaseCooldownSuperseded,{...o.Release,Next:'CooldownSuperseded'});assert.deepEqual(o.CooldownSuperseded,{Type:'Succeed',Comment:o.CooldownSuperseded.Comment,Output:{outcome:'cooldown-superseded'}});
  assert.equal(o.PathChoice.Choices.find(c=>c.Condition==="{% $path='cooldown' %}").Next,'ReadCooldownDay');
  const reads=['ReadCooldownDay','ReadCooldownHold','ReadCooldownMode','ReadCooldownGroup','ReadCooldownInstances','ReadCooldownRecord'];
  for(const[i,n]of reads.entries()){assert.match(o[n].Resource,/:(getItem|describeAutoScalingGroups|describeInstances)$/,n);assert.equal(o[n].Next,reads[i+1]??'CooldownRecheck',n);assert.deepEqual(o[n].Catch,[{ErrorEquals:['States.ALL'],Next:'Failure'}],n)}
  assert.equal(o.ReadCooldownRecord.Arguments.Key.pk.S,o.ReadCandidateRecord.Arguments.Key.pk.S.replaceAll('$group','$coolGroup'));
  const until=o.RecordCooldown.Arguments.TransactItems.at(-1).Update.ExpressionAttributeValues[':until'].N;assert.match(until,/\$coolDay\./);assert.doesNotMatch(until,/\$day\b/);
  // DynamoDB is written only by transactions, and every one that writes the day item holds the lease: no other run changes
  // the day while the lease is held. (CloseMode alone takes the mode without the lease; the fences then refuse.)
  let dayWriters=0;for(const name of ['origin-guard','od-standby','day-open','day-close','ready-check'])for(const[n,st]of Object.entries(readDoc(name).States)){const r=st.Resource??'';if(!r.includes('dynamodb'))continue;
   assert.match(r,/(dynamodb:getItem|dynamodb:transactWriteItems)$/,name+' '+n);if(!r.endsWith('transactWriteItems'))continue;
   if(!st.Arguments.TransactItems.some(x=>{const v=x.Update??x.Put??x.Delete,k=(v?.Key??v?.Item)?.pk?.S??'';return k.includes('$dayKey')||k.startsWith('day#')}))continue;dayWriters++;
   assert.ok(st.Arguments.TransactItems.some(x=>(x.Update??x.Delete)?.Key?.pk?.S==='lock#runtime'||x.Put?.Item?.pk?.S==='lock#runtime'),name+' '+n)}
  assert.ok(dayWriters>=5,'the day writers are found: '+dayWriters)});
 // A and B once more on the final build: event time and order, and the grace around the OD minimum run time.
 const runAt=async(m,t,ok,{at,...o}={})=>{const r=await launchRun(m,jst(t),ok,{...o,processedAt:at?jst(at):undefined});assert.equal(r.status,'PASS',t+' '+m.trace.slice(-4).join(','));return r};
 for(const order of [[false,true],[true,false]])await test('#154 A1 a failure and a success in the same second count as the success ('+order.map(x=>x?'success':'failure').join(' then ')+')',async()=>{
  const m=odActiveAt(jst('12:08:00'));await runAt(m,'12:08:39',false);await runAt(m,'12:09:02',false);for(const[i,ok]of order.entries())await runAt(m,'12:10:13',ok,{id:'same-'+i,at:i?'12:10:15':'12:10:14'});
  assert.equal(day(m).launchFailures.N,'0');assert.equal(day(m).launchSuccesses.N,'1');assert.equal(num(m,'launchFailuresSince'),jst('12:10:13'));noCool(await supervisedTick(m,jst('12:30:05')),'A1')});
 await test('#154 A2 an old failure delivered after the success is not counted; three later failures cool down until 60 minutes after the last',async()=>{const m=odActiveAt(jst('12:08:00'));for(const t of ['12:08:39','12:09:02','12:09:25'])await runAt(m,t,false);
  m.o.spots=[SPOT_B];await runAt(m,'12:11:10',true,{instance:SPOT_B});m.o.spots=[];await runAt(m,'12:10:50',false,{at:'12:11:30'});assert.equal(day(m).launchFailures.N,'0');
  await runAt(m,'12:12:00',false);await runAt(m,'12:12:30',false);noCool(await supervisedTick(m,jst('12:30:05')),'two new failures');
  await runAt(m,'12:31:00',false);const x=await supervisedTick(m,jst('13:00:05'));assert.ok(scaledIn(x),x.trace.join(','));assert.equal(num(m,'cooldownUntil'),jst('12:31:00')+3600000)});
 await test('#154 A3 an old success delivered after newer failures counts only the failures after it',async()=>{const m=odActiveAt(jst('12:08:00'));for(const t of ['12:08:39','12:09:02','12:09:25'])await runAt(m,t,false);
  await runAt(m,'12:08:50',true,{at:'12:09:40',instance:SPOT_B});assert.equal(day(m).launchFailures.N,'2');assert.equal(num(m,'launchFailuresSince'),jst('12:08:50'));noCool(await supervisedTick(m,jst('12:30:05')),'A3')});
 await test('#154 A4 late events from an expired window count in the window they are processed in, as launchCount and abandonCount always did (failures, churn, abandon)',async()=>{
  const m=odActiveAt(jst('10:59:00'),{odStartedAt:jst('10:55:00')});for(const t of ['11:00:00','11:00:30','11:01:00'])await runAt(m,t,false);
  await runAt(m,'11:58:00',false,{at:'12:01:00'});assert.equal(num(m,'launchWindowStart'),jst('12:01:00'));assert.equal(day(m).launchCount.N,'1');assert.equal(day(m).launchFailures.N,'1');
  await runAt(m,'12:00:30',true,{at:'12:02:00',instance:SPOT_B});await runAt(m,'12:01:30',false,{at:'12:02:30',abandon:true});
  assert.equal(day(m).launchCount.N,'3');assert.equal(day(m).launchSuccesses.N,'1');assert.equal(day(m).abandonCount.N,'1');assert.equal(day(m).launchFailures.N,'1');noCool(await supervisedTick(m,jst('12:30:05')),'A4')});
 await test('#154 A5 a cooldownUntil already past when it is written: the Spot is scaled in and the next tick resumes, over 60 minutes after the last failure',async()=>{
  const m=odActiveAt(jst('13:00:00'),{odStartedAt:jst('11:00:00'),day:{launchWindowStart:{N:String(jst('12:05:00'))},launchCount:{N:'3'},abandonCount:{N:'0'},launchFailures:{N:'3'},launchFailureTimes:{S:[jst('11:46:00'),jst('11:47:00'),jst('11:48:00')].join(',')},launchFailuresSince:{N:'0'},launchSuccesses:{N:'0'},lastLaunchFailureAt:{N:String(jst('11:48:00'))},lastLaunchEventAt:{N:String(jst('11:48:00'))}}});
  assert.ok(scaledIn(await supervisedTick(m,jst('13:00:05'))));assert.equal(num(m,'cooldownUntil'),jst('12:48:00'));const y=await supervisedTick(m,jst('13:30:05'));assert.ok(resumedSpot(y),y.trace.join(','));assert.equal(day(m).cooldownUntil.N,'0')});
 await test('#154 A6 stale failures delivered after the resume are not counted',async()=>{const{m,ticks}=await failuresOnly(undefined,{ticks:['12:30:05','13:00:05','13:30:05']});assert.ok(resumedSpot(ticks['13:30:05']));const since=num(m,'launchFailuresSince');
  for(const[t,at]of [['13:25:00','13:31:00'],['13:26:00','13:31:10'],['13:27:00','13:31:20']])await runAt(m,t,false,{at});assert.equal(day(m).launchFailures.N,'0');assert.equal(num(m,'launchFailuresSince'),since);noCool(await supervisedTick(m,jst('14:00:05')),'A6')});
 await test('#154 A8 abandons are not cleared by a later success; two of them cool down until 60 minutes after the last',async()=>{const m=odActiveAt(jst('12:08:00'));await runAt(m,'12:08:39',false,{abandon:true});await runAt(m,'12:09:25',false,{abandon:true});
  m.o.spots=[SPOT_B];await runAt(m,'12:10:00',true,{instance:SPOT_B});assert.equal(day(m).abandonCount.N,'2');assert.equal(day(m).launchFailures.N,'0');m.o.spots=[];
  const x=await supervisedTick(m,jst('12:30:05'));assert.ok(scaledIn(x),x.trace.join(','));assert.equal(num(m,'cooldownUntil'),jst('12:09:25')+3600000)});
 await test('#154 B1 a lost success: the grace keeps the Spot at 12:30 and 13:00 (OD minimum run time) and the 13:30 tick fails back',async()=>{const m=odActiveAt(jst('12:08:00'),{spotLaunchAt:jst('12:09:40')});for(const t of ['12:08:39','12:09:25','12:10:13'])await runAt(m,t,false);m.o.spots=[SPOT];
  noCool(await supervisedTick(m,jst('12:30:05')),'12:30');const t2=await supervisedTick(m,jst('13:00:05'));noCool(t2,'13:00');assert.ok(!t2.trace.includes('SelectFailback'));const t3=await supervisedTick(m,jst('13:30:05'));assert.ok(failedBack(t3),t3.trace.join(','));assert.equal(m.o.holder,SPOT)});
 await test('#154 B2 (documented limit): past the grace, a supervise inside a still current window cools the Spot down; the ticks alone fail back',async()=>{
  const setup=async()=>{const m=odActiveAt(jst('12:24:00'),{odStartedAt:jst('12:20:00'),spotLaunchAt:jst('12:27:30')});for(const t of ['12:25:00','12:26:00','12:27:00'])await runAt(m,t,false);m.o.spots=[SPOT];
   noCool(await supervisedTick(m,jst('12:30:05')),'12:30');noCool(await supervisedTick(m,jst('13:00:05')),'13:00');return m};
  const m=await setup(),e=await supervisedTick(m,jst('13:21:00'));assert.ok(scaledIn(e),e.trace.join(','));assert.equal(num(m,'cooldownUntil'),jst('12:27:00')+3600000);
  const t=await setup(),x=await supervisedTick(t,jst('13:30:05'));assert.ok(failedBack(x),x.trace.join(','));assert.ok(!scaledIn(x))});
}
// #124: the promote-od child of a prepare, 2026-12-10 12:05 on the fixture clock. The child starts at `fixed` (12:07:06.3).
// The interruption notice was recorded 91 s before (12:05:35), the API task had drained (service 0/0/0 at 12:07:08.5), the
// On-Demand host was started 83 s before (12:05:43.2) and proved just before the child (12:07:05.8), and the Spot ended 31 s
// after the child started (12:07:37). After it ended, the first Associate met its deleted interface (12:08:11.8), as observed.
export const doomedHolder=({spotEndsAfterMs=31000,...extra}={})=>{const md=fixture().store.get('mode');md.state.S='failover-prep';md.scope.S='production';delete md.armedUntil;
 const end=m=>{m.gone=true;m.o.holder='';m.o.staleEni=SPOT_ENI;m.o.spots=[];m.o.desired=0;m.o.spotState='terminated'};
 return fixture({mode:md,holder:SPOT,spots:[SPOT],desired:1,spotState:'running',odState:'running',odPublic:true,service:{desired:0,running:0,pending:0},
  instanceRecord:{pk:{S:'instance#'+SPOT},asg:{S:vars.asg_name},firstInServiceAt:{N:String(fixed-3600000)},interruptionAt:{N:String(fixed-91000)}},
  ready:{[OD]:{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(fixed-500)},validUntil:{N:String(fixed+599500)}}},
  day:{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(fixed-83000)},odDeadline:{N:String(Date.parse('2026-10-21T13:00:00.000Z'))},starts:{N:'1'}},
  // In order: a one-time change at a named state (at), the Spot ending by the clock, then Associate on a gone Spot.
  midHook:async(state,m)=>{
   if(m.o.at?.[state]&&!m.o.at[state].done){m.o.at[state].done=true;await m.o.at[state](m,end)}
   if(spotEndsAfterMs!==null&&!m.gone&&m.now>=fixed+spotEndsAfterMs)end(m);
   if(state==='Associate'){m.associatedFrom??=[];m.associatedFrom.push(m.o.spotState);if(m.gone&&!m.staleSeen){m.staleSeen=true;m.o.failures={...m.o.failures,Associate:[staleEniError(SPOT_ENI)]}}}
  },...extra})};
// The document before #124: the same graph with the skip never taken.
export const withoutSkip=()=>{const d=readDoc('origin-guard');d.States.StableSkipChoice.Choices=[];return d};
export const STABLE_SKIP_STATES=['StableSkipChoice','SkipStable','StableSkipConfirm','StableSkipConfirmed','StableSkipRevoked'];
// #184: the mails of a Spot shortage. The rule spot_capacity_unavailable mails the output of the executions that end with one of
// its outcomes; `mailed` applies the rule's own pattern, read from the source, to the output as Step Functions sends it.
const signalsRule=()=>{const tf=fs.readFileSync(path.join(here,'../runtime_orchestration.tf'),'utf8'),at=name=>{const from=tf.indexOf(name);assert.ok(from>=0,name);return tf.slice(from,tf.indexOf('\n}\n',from))};return{rule:at('resource "aws_cloudwatch_event_rule" "spot_capacity_unavailable"'),target:at('resource "aws_cloudwatch_event_target" "spot_capacity_unavailable"'),failed:at('resource "aws_cloudwatch_event_rule" "runtime_orchestration_failed"')}};
export const noticeOutcomes=()=>signalsRule().rule.match(/output\s+= \[for outcome in \[([^\]]+)\] : \{ wildcard = "\*\$\{outcome\}\*" \}\]/)[1].match(/[a-z-]+/g);
export const mailed=r=>r.status==='PASS'&&noticeOutcomes().some(x=>JSON.stringify(r.output??{}).includes(x))?r.output:undefined;
export const NO_CAPACITY=['There is no Spot capacity available that matches your request. Launching EC2 instance failed.','We currently do not have sufficient t3a.medium capacity in the Availability Zone you requested (ap-northeast-1a). Our system will be working on provisioning additional capacity. You can currently get t3a.medium capacity by not specifying an Availability Zone in your request or choosing ap-northeast-1c. Launching EC2 instance failed.'];
// One launch event through origin-guard, with the message Auto Scaling gives a failure (message null: the event has none).
export const mailRun=(m,at,ok,{message=NO_CAPACITY[0],doc,processedAt,id,...opts}={})=>{const e=launchEvent(at,ok,{id,...opts});if(!ok){if(message===null)delete e.event.detail.StatusMessage;else e.event.detail.StatusMessage=message}m.now=processedAt??at+1500;return replay(doc??readDoc('origin-guard'),m,e,1500,'notice-'+at+'-'+(id??''))};
const superviseMail=async(m,at,doc,name='supervise-'+at)=>{m.now=at;return replay(doc??readDoc('od-standby'),m,{trigger:'manual',scheduledTime:'manual-'+name,action:'supervise',reason:'od-active'},1500,name)};
export const cooledDown=async(d=launchDocs(),{times=['12:08:39','12:09:25','12:10:13'],tick='12:30:05',...opts}={})=>{const m=odActiveAt(jst('12:08:00'),opts);for(const t of times)assert.equal((await mailRun(m,jst(t),false,{doc:d.guard})).status,'PASS',m.trace.join(','));return{m,r:await superviseMail(m,jst(tick),d.standby)}};
async function launchNoticeTests(test){
 const free=m=>assert.ok(!m.store.has('lock#runtime'),'the lease is released');
 await test('#184 the rule: SUCCEEDED ends of origin-guard and od-standby alone, by three outcomes that only their own ends give; the output is the whole message',async()=>{const{rule,target,failed}=signalsRule();
  assert.match(rule,/source\s+= \["aws\.states"\]/);assert.match(rule,/status\s+= \["SUCCEEDED"\]/);assert.match(rule,/stateMachineArn = \[local\.runtime_state_machine_arns\["origin_guard"\], local\.runtime_state_machine_arns\["od_standby"\]\]/);assert.doesNotMatch(rule,/aws\.autoscaling/);
  assert.match(target,/input_path = "\$\.detail\.output"/);assert.doesNotMatch(target,/input_transformer/);assert.match(failed,/status\s+= \["FAILED", "TIMED_OUT", "ABORTED"\]/);
  assert.deepEqual(noticeOutcomes(),['spot-launch-failing','spot-cooldown-started','spot-resumed']);const ends={};
  for(const name of names)for(const[n,st]of Object.entries(readDoc(name).States))if(st.Type==='Succeed'&&noticeOutcomes().some(x=>JSON.stringify(st.Output??{}).includes(x)))ends[name+'/'+n]=st.Output.outcome;
  assert.deepEqual(ends,{'origin-guard/SpotLaunchFailing':'spot-launch-failing','od-standby/SpotCooldownStarted':'spot-cooldown-started','od-standby/SpotResumed':'spot-resumed'})});
 await test('#184 an end that is mailed comes after the released lease, and nothing leads from it or its release back into the work',async()=>{for(const[name,steps]of [['origin-guard',[['RecordLaunchDay','ReleaseLaunchTally','LaunchNoticeChoice']]],['od-standby',[['CoolSpot','ReleaseCooldown','SpotCooldownStarted'],['ResetCooldown','ReleaseResume','SpotResumed']]]]){const states=readDoc(name).States;
  for(const[work,release,next]of steps){assert.equal(states[work].Next,release);assert.equal(states[release].Next,next);assert.deepEqual(states[release].Catch,states.Release.Catch);assert.deepEqual(states[release].Arguments,states.Release.Arguments);assert.deepEqual(Object.entries(states).filter(([,x])=>x.Next===release).map(([n])=>n),[work])}}
  const choice=readDoc('origin-guard').States.LaunchNoticeChoice;assert.deepEqual([choice.Default,choice.Choices.map(x=>x.Next)],['Done',['SpotLaunchFailing']])});
 await test('#184 the shortage of 2026-12-14 (14 failures, 11:07:52 to 11:28:33): one mail at the first failure, one at the pause',async()=>{const m=odActiveAt(jst('11:07:00'),{odStartedAt:jst('11:05:23')}),mails=[];
  for(const t of ['11:07:52','11:08:02','11:08:12','11:08:23','11:09:23','11:10:24','11:11:25','11:12:25','11:13:26','11:14:27','11:16:27','11:18:28','11:20:29','11:28:33']){const r=await mailRun(m,jst(t),false,{message:NO_CAPACITY[t<'11:09'?0:1]});assert.equal(r.status,'PASS',m.trace.join(','));free(m);if(mailed(r))mails.push([t,mailed(r).outcome,mailed(r).cause])}
  const tick=await superviseMail(m,jst('11:30:05'));assert.equal(tick.status,'PASS',m.trace.join(','));free(m);const mail=mailed(tick);mails.push(['tick',mail.outcome,mail.until]);assert.deepEqual(mails,[['11:07:52','spot-launch-failing','capacity'],['tick','spot-cooldown-started','12:28']]);
  assert.match(mail.notice,/paused until 12:28 JST/);assert.match(mail.notice,/resumes them and sends a mail/);assert.equal(m.o.desired,0)});
 await test('#184 a second shortage of the same day sends its own mail: a success ends the first one',async()=>{const m=odActiveAt(jst('12:08:00')),out=[];for(const[t,ok]of [['12:08:39',false],['12:09:25',false],['12:10:13',true],['12:20:00',false],['12:21:00',false]]){m.o.spots=ok?[SPOT]:[];out.push(!!mailed(await mailRun(m,jst(t),ok)))}assert.deepEqual(out,[true,false,false,true,false])});
 await test('#184 failures that go on past the 60-minute window (no pause outside od-active) send one more mail per window',async()=>{const m=odActiveAt(jst('12:08:00')),out=[];for(const t of ['12:08:39','12:40:00','13:08:00','13:09:00','13:20:00'])out.push(!!mailed(await mailRun(m,jst(t),false)));assert.deepEqual(out,[true,false,false,true,false])});
 await test('#184 both capacity messages on record count as a shortage; any other message, or none, is mailed each time as another cause',async()=>{for(const message of NO_CAPACITY){const m=odActiveAt(jst('12:08:00'));const mail=mailed(await mailRun(m,jst('12:08:39'),false,{message}));assert.equal(mail.cause,'capacity');assert.match(mail.notice,/lack of capacity/);assert.equal(mailed(await mailRun(m,jst('12:09:39'),false,{message})),undefined)}
  for(const message of ['You have requested more vCPU capacity than your current vCPU limit of 32 allows for the instance bucket that the specified instance type belongs to. Launching EC2 instance failed.','Max spot instance count exceeded. Launching EC2 instance failed.','You are not authorized to perform this operation. Launching EC2 instance failed.','The requested configuration is currently not supported. Launching EC2 instance failed.','Instance failed to complete user\'s Lifecycle Action: Lifecycle Action was abandoned',null]){const m=odActiveAt(jst('12:08:00'));
   assert.ok(mailed(await mailRun(m,jst('12:08:39'),false)));for(const t of ['12:09:39','12:10:39']){const mail=mailed(await mailRun(m,jst(t),false,{message}));assert.equal(mail?.cause,'other',String(message));assert.match(mail.notice,/other than capacity/);free(m)}}});
 await test('#184 late events: a failure older than the recorded success is not mailed, with or without a failure after it',async()=>{const m=odActiveAt(jst('12:08:00'));m.o.spots=[SPOT];await mailRun(m,jst('12:10:00'),true);assert.equal(mailed(await mailRun(m,jst('12:09:00'),false,{processedAt:jst('12:10:05')})),undefined);
  assert.ok(mailed(await mailRun(m,jst('12:11:00'),false)));assert.equal(mailed(await mailRun(m,jst('12:09:30'),false,{processedAt:jst('12:11:05')})),undefined)});
 await test('#184 a success, a redelivered failure and every other signal are not mailed',async()=>{const m=odActiveAt(jst('12:08:00'));assert.ok(mailed(await mailRun(m,jst('12:08:39'),false,{id:'one'})));const again=await mailRun(m,jst('12:08:39'),false,{id:'one',processedAt:jst('12:08:50')});assert.equal(again.status,'FAIL');assert.equal(mailed(again),undefined);
  m.o.spots=[SPOT];assert.equal(mailed(await mailRun(m,jst('12:12:00'),true)),undefined);const x=odActiveAt(jst('12:08:00'));assert.equal(mailed(await superviseMail(x,jst('12:30:05'))),undefined)});
 await test('#184 a run that cannot record the failure or release its lease ends FAILED: the failure rule mails it, this one does not',async()=>{for(const failAt of ['ReadLaunchDay','RecordLaunchDay','ReleaseLaunchTally']){const m=odActiveAt(jst('12:08:00'));m.o.failAt=failAt;const r=await mailRun(m,jst('12:08:39'),false);assert.equal(r.status,'FAIL',failAt);assert.equal(mailed(r),undefined)}
  for(const failAt of ['RecordCooldown','CoolSpot','ReleaseCooldown']){const m=(await cooledDown(undefined,{tick:'12:10:20',times:['12:08:39']})).m;for(const t of ['12:11:39','12:12:39'])await mailRun(m,jst(t),false);m.o.failAt=failAt;const r=await superviseMail(m,jst('12:30:05'));assert.equal(r.status,'FAIL',failAt);assert.equal(mailed(r),undefined)}});
 for(const[label,opts,expected]of [['a resume possible',{},true],['three On-Demand starts',{day:{starts:{N:'3'}}},false],['two failbacks',{day:{failbacks:{N:'2'}}},false],['a failback ban past the end of the pause',{day:{failbackBanUntil:{N:String(jst('13:10:14'))}}},false],['a failback ban over by then',{day:{failbackBanUntil:{N:String(jst('13:10:13'))}}},true]])
  await test('#184 the pause mail says whether a tick is expected to resume today: '+label,async()=>{const{m,r}=await cooledDown(undefined,opts);const mail=mailed(r);assert.equal(mail?.until,'13:10',m.trace.join(','));assert.equal(mail.notice.includes('No tick is expected to resume them today'),!expected,mail.notice);assert.equal(mail.notice.includes('sends a mail, if a failback is still possible then'),expected)});
 for(const[last,until,expected]of [['19:29:59','20:29',true],['19:30:00','20:30',false]])await test('#184 the pause mail near the end of the day: until '+until,async()=>{const m=odActiveAt(jst('19:20:00'),{odStartedAt:jst('19:00:00'),day:{odDeadline:{N:String(jst('22:00:00'))}}});for(const t of ['19:28:00','19:29:00',last])await mailRun(m,jst(t),false);const mail=mailed(await superviseMail(m,jst('19:30:05')));assert.equal(mail?.until,until,m.trace.join(','));assert.equal(mail.notice.includes('No tick is expected'),!expected)});
 await test('#184 the resume is mailed once, and the next failure starts a new shortage',async()=>{const{m}=await cooledDown();assert.equal(mailed(await superviseMail(m,jst('13:00:05'))),undefined);const mail=mailed(await superviseMail(m,jst('13:30:05')));assert.equal(mail?.outcome,'spot-resumed',m.trace.join(','));free(m);assert.equal(m.o.desired,1);assert.equal(mailed(await mailRun(m,jst('13:31:00'),false))?.outcome,'spot-launch-failing')});
 await test('#184 the mails name no instance, ARN, account or address',async()=>{const m=odActiveAt(jst('12:08:00')),texts=[];for(const message of [NO_CAPACITY[0],'Encoded authorization failure message: MOCK arn:aws:iam::111111111111:role/MOCK '+SPOT])texts.push(mailed(await mailRun(m,jst('12:08:39')+texts.length*60000,false,{message})));const c=await cooledDown();texts.push(mailed(c.r));texts.push(mailed(await superviseMail(c.m,jst('13:30:05'))));assert.equal(texts.filter(Boolean).length,4);for(const x of texts)assert.doesNotMatch(JSON.stringify(x),/i-[0-9a-f]{8}|arn:|\d{12}|\d+\.\d+\.\d+\.\d+|MOCK/)});
}

async function stableSkipTests(test){
 const guard=readDoc('origin-guard'),od=OD;
 const promote=(m,doc=guard,input=promoteOdInput())=>replay(doc,m,input,2000);
 const seen=(m,state)=>m.trace.filter(x=>x===state).length,calls=(m,state)=>m.calls.filter(x=>x.state===state).length,mode=m=>m.store.get('mode').state.S;
 const elapsed=m=>m.now-fixed;
 const promoted=(r,m,label)=>{assert.equal(r.status,'PASS',label+' '+m.trace.slice(-6).join(','));assert.equal(m.o.holder,od,label);assert.equal(mode(m),'od-active',label);assert.ok(!m.store.has('lock#runtime'),label+' lease released');assert.equal(m.store.get('promotion').holder.S,od,label)};
 const skipped=(m,label)=>{assert.equal(seen(m,'SkipStable'),1,label);assert.equal(seen(m,'StableSkipConfirmed'),1,label);assert.equal(seen(m,'WaitStable'),0,label);assert.equal(seen(m,'StableSkipRevoked'),0,label)};
 const waited=(m,label)=>{assert.equal(seen(m,'WaitStable'),1,label);assert.equal(seen(m,'SkipStable'),0,label);assert.ok(elapsed(m)>=60000,label)};

 await test('#124 static: the skip sits only between Dispatch and the wait, is confirmed once before StablePromotionPolicy, and the wait stays 60 s',()=>{
  const st=guard.States,cond=st.StableSkipChoice.Choices[0].Condition;
  assert.equal(st.Dispatch.Default,'StableSkipChoice');assert.equal(st.StableSkipChoice.Choices.length,1);assert.equal(st.StableSkipChoice.Choices[0].Next,'SkipStable');assert.equal(st.StableSkipChoice.Default,'WaitStable');
  assert.equal(st.SkipStable.Next,'ReReadTarget');assert.deepEqual(st.SkipStable.Assign,{stableSkip:'pending'});assert.equal(st.WaitStable.Seconds,60);assert.equal(st.WaitStable.Next,'ReReadTarget');
  assert.equal(st.ReadHolderRecord.Next,'StableSkipConfirm');assert.deepEqual(st.StableSkipConfirm.Choices.map(c=>[c.Condition,c.Next]),[["{% $stableSkip!='pending' %}",'StablePromotionPolicy'],[cond,'StableSkipConfirmed']]);
  assert.equal(st.StableSkipConfirm.Default,'StableSkipRevoked');assert.equal(st.StableSkipConfirmed.Next,'StablePromotionPolicy');assert.equal(st.StableSkipRevoked.Next,'WaitStable');assert.deepEqual(st.StableSkipRevoked.Assign,{stableSkip:'revoked'});
  assert.equal(st.Init.Assign.stableSkip,'');
  const into=n=>Object.entries(st).filter(([,x])=>[x.Next,x.Default,...(x.Choices??[]).map(c=>c.Next),...(x.Catch??[]).map(c=>c.Next)].includes(n)).map(([k])=>k).sort();
  assert.deepEqual(into('StablePromotionPolicy'),['StableSkipConfirm','StableSkipConfirmed']);assert.deepEqual(into('StableSkipChoice'),['Dispatch']);assert.deepEqual(into('WaitStable'),['StableSkipChoice','StableSkipRevoked']);
  for(const part of ["$request.intent='promote-od'","$mode.state.S='failover-prep'","$service.DesiredCount=0 and $service.RunningCount=0 and $service.PendingCount=0","$number($ready.readyAt.N)>=$number($tickDay.odStartedAt.N)","$millis()-$signalAt<600000"])assert.ok(cond.includes(part),part);
  assert.ok(!cond.includes('rebalanceAt'),'a rebalance recommendation alone never skips');
  for(const name of ['day-open','ready-check','day-close','od-standby'])for(const n of STABLE_SKIP_STATES)assert.ok(!(n in readDoc(name).States),name+' '+n)});

 await test('#124 12-10 replay: the same evidence before and after; the skip moves the address from the running Spot once, 75 s sooner, with no deleted-interface retry',async()=>{
  const before=doomedHolder(),b=await promote(before,withoutSkip());promoted(b,before,'before');
  assert.equal(seen(before,'WaitStable'),1);assert.equal(calls(before,'Associate'),2,'the 12-10 path: the first Associate meets the deleted interface');assert.equal(seen(before,'AssociateFailure'),1);
  assert.equal(elapsed(before),85000,'60 s wait + 15 s retry wait + 10 s WaitAddress (12-10: 12:07:06.3 to 12:08:30.6, 84.3 s)');
  const after=doomedHolder(),a=await promote(after);promoted(a,after,'after');skipped(after,'after');
  assert.equal(calls(after,'Associate'),1);assert.deepEqual(after.associatedFrom,['running'],'the address leaves a Spot that is still running');assert.equal(seen(after,'ClassifyAssociateError'),0);
  assert.equal(seen(after,'StableSnapshot'),1,'still re-read in full under the lease');assert.equal(seen(after,'FenceAssociate'),1);assert.equal(elapsed(after),10000,'WaitAddress only');
  assert.equal(elapsed(before)-elapsed(after),75000)});

 await test('#204 #124: the skipping promote-od child goes from ReadHolderReady to ReadHolderRecord through StableIntentChoice alone: no read added under the lease, a failing re-read cannot reach it, WaitAddress only',async()=>{
  const m=doomedHolder({failAt:'ReadStableMode',error:'States.TaskFailed'});const r=await promote(m);promoted(r,m,'rev3');skipped(m,'rev3');assert.equal(seen(m,'StableIntentChoice'),1);
  for(const n of ['ReadStableMode','ReadStableDay','StablePrepareChoice','StablePrepareOwns'])assert.equal(seen(m,n),0,n);
  assert.equal(calls(m,'ReadStableMode')+calls(m,'ReadStableDay'),0);assert.equal(calls(m,'Associate'),1);assert.equal(elapsed(m),10000)});
 for(const[label,edit]of[
  ['no interruption notice or terminate hook (a transient health failure)',m=>{delete m.store.get('instance#'+SPOT).interruptionAt}],
  ['a rebalance recommendation alone',m=>{const r=m.store.get('instance#'+SPOT);delete r.interruptionAt;r.rebalanceAt={N:String(fixed-60000)}}],
  ['the notice is 10 minutes old',m=>{m.store.get('instance#'+SPOT).interruptionAt.N=String(fixed-600000)}],
  ['the notice is later than now',m=>{m.store.get('instance#'+SPOT).interruptionAt.N=String(fixed+1000)}],
  ['the service still wants a task',m=>{m.o.service.desired=1}],['a task is still running',m=>{m.o.service.running=1}],['a task is pending',m=>{m.o.service.pending=1}],
  ['the holder is already shutting down',m=>{m.o.spotState='shutting-down'}],['the holder has another instance profile',m=>{m.o.badSpotProfile=true}],
  ['the mode is degraded',m=>{m.store.get('mode').state.S='degraded'}],
  ['the proof is older than this start',m=>{m.store.get('ready#'+od).readyAt.N=String(fixed-90000)}],['the proof has no readyAt',m=>{delete m.store.get('ready#'+od).readyAt}],
  ['no start recorded today',m=>{delete m.store.get('day#2026-10-21').odStartedAt}],
 ])await test('#124 the wait is kept: '+label,async()=>{const m=doomedHolder();edit(m);const r=await promote(m);promoted(r,m,label);waited(m,label)});
 await test('#124 a terminate hook counts like the interruption notice',async()=>{const m=doomedHolder();const r0=m.store.get('instance#'+SPOT);delete r0.interruptionAt;r0.terminatingAt={N:String(fixed-30000)};const r=await promote(m);promoted(r,m,'hook');skipped(m,'hook')});

 await test('#124 a transient health failure keeps the wait, and a Spot healthy again within it is kept (spot-recovered)',async()=>{
  const m=doomedHolder({spotEndsAfterMs:null,at:{ReReadTarget:async x=>{x.o.service={desired:1,running:1,pending:0};x.store.set('ready#'+SPOT,{pk:{S:'ready#'+SPOT},instanceId:{S:SPOT},sha:{S:vars.expected_image_sha},taskDefinition:{S:TD},readyAt:{N:String(x.now)},validUntil:{N:String(x.now+600000)}})}}});
  delete m.store.get('instance#'+SPOT).interruptionAt;const r=await promote(m);
  assert.equal(r.status,'PASS',m.trace.join(','));waited(m,'health');assert.ok(m.trace.includes('AbortOdMode'));assert.equal(calls(m,'Associate'),0);assert.equal(m.o.holder,SPOT);assert.equal(mode(m),'spot-active')});

 for(const[label,change]of[
  ['a task starts between the decision and the lease',(x)=>{x.o.service={desired:1,running:0,pending:1}}],
  ['the Spot ends between the decision and the lease',(x,end)=>end(x)],
  ['the address moves to the On-Demand host between the decision and the lease',(x)=>{x.o.holder=od}],
 ])await test('#124 revoked under the lease, the wait is kept: '+label,async()=>{
  const m=doomedHolder({at:{ReReadTarget:change}});const r=await promote(m);assert.equal(r.status,'PASS',m.trace.join(','));assert.equal(m.o.holder,od);assert.equal(mode(m),'od-active');
  assert.equal(seen(m,'SkipStable'),1);assert.equal(seen(m,'StableSkipRevoked'),1);assert.equal(seen(m,'StableSkipConfirmed'),0);assert.equal(seen(m,'WaitStable'),1);assert.ok(elapsed(m)>=60000)});

 await test('#124 the Spot ends between the confirmed snapshot and Associate: its deleted interface is retried as in P0, with no wait',async()=>{
  const m=doomedHolder({spotEndsAfterMs:null,at:{Associate:async(x,end)=>end(x)}});const r=await promote(m);
  promoted(r,m,'race');assert.deepEqual(m.associatedFrom,['terminated','terminated']);skipped(m,'race');assert.equal(calls(m,'Associate'),2);assert.equal(seen(m,'AssociateFailure'),1);assert.equal(seen(m,'StableSnapshot'),2);assert.equal(elapsed(m),25000,'15 s retry wait + 10 s WaitAddress')});
 await test('#124 the same race without a skip keeps the P0 refusal: a running holder in the snapshot is not retried',async()=>{
  const m=doomedHolder({spotEndsAfterMs:null,service:{desired:1,running:1,pending:0},at:{Associate:async(x,end)=>end(x)}});const r=await promote(m);
  assert.equal(r.status,'FAIL');waited(m,'no skip');assert.equal(calls(m,'Associate'),1);assert.equal(seen(m,'AssociateFailure'),0);assert.equal(mode(m),'degraded')});
 await test('#124 other errors after a skip still fail as before (access denied)',async()=>{
  const m=doomedHolder({spotEndsAfterMs:null,failures:{Associate:[accessDeniedError()]}});const r=await promote(m);assert.equal(r.status,'FAIL');skipped(m,'denied');assert.equal(calls(m,'Associate'),1);assert.equal(seen(m,'AssociateFailure'),0);assert.equal(mode(m),'degraded')});

 await test('#124 other intents keep the wait: failback, and restore-od on the same evidence',async()=>{
  const f=failbackChild();const a=await replay(guard,f,failbackInput(),2000);assert.equal(a.status,'PASS',f.trace.join(','));assert.equal(seen(f,'WaitStable'),1);assert.equal(seen(f,'SkipStable'),0);
  const m=doomedHolder({spotEndsAfterMs:null});const r=await promote(m,guard,{trigger:'manual',scheduledTime:'manual-MOCK-RestoreRequest',intent:'restore-od'});assert.equal(r.status,'PASS',m.trace.join(','));waited(m,'restore-od')});

 await test('#124 lease hand-off: the od-standby parent still waits for a child that skipped, then runs its end-to-end proof',async()=>{
  const m=raceFixture([readyResult()],{},{holder:raceSpot,service:{desired:0,running:0,pending:0},instanceRecord:{pk:{S:'instance#'+raceSpot},asg:{S:vars.asg_name},firstInServiceAt:{N:String(fixed-3600000)},interruptionAt:{N:String(fixed-5000)}}});
  const r=await handoff({doc:readDoc('od-standby'),m,input:prepareInput(),start:'ReadOdPromotion',childInput:{trigger:'manual',scheduledTime:'manual-standby-PromoteOd',intent:'promote-od'},hold:'VerifyAddress',release:(s,c)=>s==='ReacquireE2e'&&c===2});
  assert.equal(r.parent.status,'PASS',JSON.stringify(r.parent.error));assert.equal(r.child.status,'PASS');assert.equal(r.leaseAtHold,'child');assert.equal(r.waits('ReacquireE2e'),1);
  skipped(m,'child');assert.equal(m.o.holder,od);assert.equal(mode(m),'od-active');assert.ok(m.calls.some(x=>x.state==='OdEndToEnd'));assert.ok(!m.store.has('lock#runtime'))});
}
// #204. A guard-health prepare (od-standby's RequestHealthFailover on the holder's second failed refresh) has no notice on
// the holder: the Spot is up, only its smoke fails, and its ready# from before the failures can still be valid. A reconcile
// run in the boot wait missed PrepareOwnsFailover and moved the mode back to spot-active (RecoverObserved); each revert
// counted as a promotion, so a later prepare could meet the 30-minute limit and stay in failover-prep with the address on the
// failing Spot. The promote-od child kept the failing Spot (AbortOdMode), and each new prepare took one of the day's three
// starts. The holder's healthFailures (HOLDER_HEALTH_FAILED) is now evidence in both places, like the notice.
async function guardHealthPrepareTests(test){
 const ecsStopped=m=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-ecs-stopped-'+m.now,source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}}});
 const schedulerTick=m=>({trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()});
 const holderRecord=m=>m.store.get('instance#'+raceSpot)??{};
 const failures=(m,hf)=>{const r={...holderRecord(m),pk:{S:'instance#'+raceSpot},asg:{S:vars.asg_name}};if(hf===null)delete r.healthFailures;else r.healthFailures={N:hf};m.store.set('instance#'+raceSpot,r);return m};
 // The request od-standby sends on the second failure, taken from a real refresh run.
 const failing=failures(failingRefresh(null),'1');await replay(readDoc('od-standby'),failing,guardHealth(),1500);
 const requests=failing.writes.filter(x=>x.operation==='startExecution').map(x=>JSON.parse(x.args.Input)).filter(x=>x.action==='prepare');
 assert.equal(requests.length,1);assert.equal(requests[0].trigger,'manual');assert.equal(requests[0].reason,'health-failed-twice');
 // A prepare with origin-guard runs before the parent's call of `at`, then the real promote-od child; the Spot stays up.
 const prepare=async({runs=[],at='PollBoot',hf='2',input=()=>requests[0],readyFor=540000,promotion,edit=()=>{}}={})=>{const seen=[],children=[];
  const m=raceFixture([notReady(),readyResult()],{[at]:async x=>{for(const[k,make]of runs){const from=x.trace.length,w=x.writes.length;const r=await guardRun(x,make(x),'guard-'+k);seen.push({k,status:r.status,trace:x.trace.slice(from),writes:x.writes.slice(w)})}},
   ReadOdPromotion:async x=>{const from=x.trace.length;const r=await guardPromote(x);children.push({status:r.status,trace:x.trace.slice(from)});if(x.trace.slice(from).includes('AbortOdMode'))await stopChild(x)}},{holder:raceSpot,...(promotion?{promotion}:{})});
  failures(m,hf);m.store.get('ready#'+raceSpot).validUntil={N:String(fixed+readyFor)};edit(m);
  const r=await replay(readDoc('od-standby'),m,input(),3000,'prepare');if(m.hookError)throw m.hookError;return {r,m,seen,children}};
 const owned=s=>{assert.equal(s.status==='PASS'&&s.trace.at(-1)==='PrepareOwnsFailover',true,s.k+' '+s.trace.slice(-4).join(','));assert.deepEqual(s.writes,[],s.k)};
 const stops=m=>m.writes.filter(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).action==='stop').length;
 const failedOver=(r,m,moves='1')=>{assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,OD);
  assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1);assert.equal(m.store.get('day#2026-10-21').starts.N,'1');assert.equal(m.store.get('promotion').dayMoves.N,moves);assert.equal(stops(m),0);assert.equal(m.store.has('lock#runtime'),false)};
 const odNotices=[['ecs-stopped',ecsStopped],['od-pending',x=>odStateEvent(x,'pending')],['od-running',x=>odStateEvent(x,'running')]];
 const twoMoves=()=>({pk:{S:'promotion'},holder:{S:raceSpot},target:{S:raceSpot},at:{N:String(fixed-600000)},day:{S:'2026-10-21'},dayMoves:{N:'2'},times:{L:[{N:String(fixed-1200000)},{N:String(fixed-600000)}]},ttl:{N:'1'}});

 await test('#204 guard-health prepare: the reconcile runs in its boot wait end prepare-owns-failover with no lease and no write, and the failover completes with one start and one move',async()=>{
  const{r,m,seen,children}=await prepare({runs:[['tick',schedulerTick],...odNotices,['reconcile',x=>reconcile(x,'tick')]]});
  assert.equal(seen.length,5);seen.forEach(owned);assert.ok(!m.trace.includes('SpotActive')&&!m.trace.includes('AbortOdMode'));assert.equal(children.length,1);assert.ok(children[0].trace.includes('StableTarget'),children[0].trace.slice(-4).join(','));failedOver(r,m)});
 for(const hf of ['2','3'])await test('#204 guard-health prepare: its promote-od child does not keep the failing Spot on a ready# from before the failures (healthFailures '+hf+')',async()=>{
  const{r,m,children}=await prepare({hf});assert.ok(!children[0].trace.includes('AbortOdMode')&&children[0].trace.includes('StableTarget'),children[0].trace.slice(-4).join(','));failedOver(r,m)});
 await test('#204 guard-health prepare after a promotion 10 minutes before (the morning one, a failback): one prepare and two moves, not a failover-prep stuck at the 30-minute limit',async()=>{
  const{r,m,seen}=await prepare({promotion:recoveredPromotion(raceSpot,fixed-600000),runs:[['tick',schedulerTick],['ecs-stopped',ecsStopped]]});seen.forEach(owned);failedOver(r,m,'2');assert.equal(m.store.get('promotion').times.L.length,2)});
 await test('#204 guard-health prepare with the holder ready# expired: the boot-wait runs no longer fail at PromotionPolicy (no alert) and the failover completes',async()=>{
  const{r,m,seen}=await prepare({readyFor:-1,runs:[['tick',schedulerTick],['ecs-stopped',ecsStopped]]});seen.forEach(owned);assert.ok(seen.every(s=>!s.trace.includes('PromotionPolicy')));failedOver(r,m)});

 // Unchanged: the spot-recovered abort (#99) below two failures, the reconcile path of a prepare with no evidence on the holder, the limits, the orphan
 // bound and every mode but failover-prep.
 for(const hf of [null,'0','1'])await test('#204 unchanged: the promote-od child of a prepare with no evidence on the holder still keeps a Spot healthy again at healthFailures '+hf+' (spot-recovered)',async()=>{
  const{r,m,children}=await prepare({hf,input:prepareInput,readyFor:86400000,promotion:recoveredPromotion(raceSpot)});
  ended(r,m,'SpotRecovered');assert.ok(children[0].trace.includes('AbortOdMode'));assert.equal(m.o.holder,raceSpot);assert.equal(m.o.odState,'stopped')});
 await test('#204 unchanged: a prepare with no notice and no health failure is still moved back by a reconcile run in its boot wait (RecoverObserved)',async()=>{
  const{r,m,seen}=await prepare({hf:null,input:prepareInput,runs:[['tick',schedulerTick]]});
  assert.equal(seen[0].status,'PASS');assert.ok(seen[0].trace.includes('RecoverObserved')&&seen[0].trace.includes('SpotActive'),seen[0].trace.slice(-4).join(','));assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'spot-active')});
 await test('#204 unchanged limits: with two promotions in the last 30 minutes the promote-od child of a guard-health prepare is still refused, and the boot-wait run writes nothing',async()=>{
  const{r,m,seen,children}=await prepare({promotion:twoMoves(),runs:[['tick',schedulerTick]]});owned(seen[0]);
  assert.equal(children[0].status,'FAIL');assert.equal(children[0].trace.at(-2),'PromotionPolicy',children[0].trace.slice(-3).join(','));assert.equal(r.status,'FAIL');assert.equal(m.o.holder,raceSpot);
  assert.equal(m.store.get('promotion').dayMoves.N,'2');assert.equal(m.calls.filter(x=>x.state==='Associate').length,0)});
 for(const[ago,end]of[[QUIESCE-60000,'PrepareOwnsFailover'],[QUIESCE+60000,'OrphanDegraded']])await test('#204 unchanged orphan bound: a guard-health prepare that never ended, '+(ago<QUIESCE?'60 s before':'60 s after')+' the 80-minute bound, ends '+end,async()=>{
  const m=failures(preparing(raceFixture([readyResult()],{},{holder:raceSpot}),fixed-ago),'2');const r=await guardRun(m,schedulerTick(m),'guard-orphan');
  assert.equal(r.status,'PASS');assert.ok(m.trace.includes(end),m.trace.slice(-4).join(','));assert.ok(!m.trace.includes('SpotActive'));
  if(ago<QUIESCE){assert.equal(m.trace.at(-1),end);noWrites(m)}assert.equal(m.store.get('mode').state.S,ago<QUIESCE?'failover-prep':'degraded')});
 await test('#204 unchanged outside failover-prep: in degraded a healthy, ready holder at healthFailures 2 is still recovered (RecoverObserved)',async()=>{
  const m=failures(raceFixture([readyResult()],{},{holder:raceSpot}),'2');m.store.get('mode').state.S='degraded';const r=await guardRun(m,schedulerTick(m),'guard-degraded');
  assert.equal(r.status,'PASS');assert.ok(m.trace.includes('RecoverObserved')&&m.trace.includes('SpotActive'),m.trace.slice(-4).join(','));assert.equal(m.store.get('mode').state.S,'spot-active')});

 // origin-guard cannot tell a count left from before a recovery from a guard-health prepare's: the stored state is the same, so a
 // Spot with a new ready# and 2 left is replaced by a prepare, not kept. Since #205 every Spot attestation sets the count to 0
 // with its ready# (healthResetTests runs the real failback before the prepare), so no definition leaves this state.
 for(const[hf,kept]of[['2',false],['0',true]])await test('#204 trade-off: a prepare with a new ready# of a Spot at healthFailures '+hf+(kept?' keeps it (spot-recovered)':' fails over to the On-Demand host'),async()=>{
  const{r,m,children}=await prepare({hf,input:prepareInput,promotion:recoveredPromotion(raceSpot,fixed-50000),edit:x=>{const rd=x.store.get('ready#'+raceSpot);rd.readyAt={N:String(fixed-60000)};rd.validUntil={N:String(fixed+540000)}}});
  if(kept){ended(r,m,'SpotRecovered');assert.ok(children[0].trace.includes('AbortOdMode'));assert.equal(m.o.holder,raceSpot)}else{assert.ok(!children[0].trace.includes('AbortOdMode'));failedOver(r,m,'2')}});
 // The window: a run that reads the mode after FailoverMode and the day before RecordStart (no odStartedAt; 111 ms on 12-21,
 // and the run reads the mode first and the day last) misses PrepareOwnsFailover and waits for the prepare's lease. Under the
 // lease it reads the mode and the day again and takes the same branch on them (StablePrepareChoice): no write. The prepare's
 // progress (RecordStart, the host started, the boot release) is applied at the run's Bootstrap after 20 s of lease wait.
 const prepareLease=m=>m.store.set('lock#runtime',{pk:{S:'lock#runtime'},owner:{S:'arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:prepare'},lockToken:{S:'prepare'},expiresAt:{N:String(fixed+vars.lease_ms)},writeUntil:{N:String(fixed+vars.write_window_ms)},redriveCount:{N:'0'},ttl:{N:'1'}});
 const windowRun=async({hf='2',from='failover-prep',startedAt=()=>fixed+1,then=()=>{}}={})=>{
  const m=failures(raceFixture([readyResult()],{},{holder:raceSpot}),hf);m.store.get('mode').state.S=from;prepareLease(m);
  withHook(m,async(s,x)=>{if(s==='Bootstrap'&&x.now>=fixed+20000&&!x.booted){x.booted=true;preparing(x,startedAt(x));x.store.delete('lock#runtime');then(x)}});
  const r=await guardRun(m,ecsStopped(m),'guard-window');assert.ok(m.booted);return {r,m}};
 const leftToPrepare=(r,m)=>{assert.equal(r.status,'PASS');assert.ok(m.trace.includes('BootstrapBusy')&&m.trace.includes('StablePrepareOwns')&&!m.trace.includes('StablePromotionPolicy'),m.trace.slice(-5).join(','));
  assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(stops(m),0);assert.equal(m.calls.filter(x=>x.state==='Associate').length,0);assert.equal(m.o.odState,'running');assert.equal(m.store.has('lock#runtime'),false)};
 const movedBack=(r,m)=>{assert.equal(r.status,'PASS');assert.ok(m.trace.includes('SpotActive')&&!m.trace.includes('StablePrepareOwns'),m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(stops(m),1)};
 for(const hf of ['2','3'])await test('#204 window: a run between FailoverMode and RecordStart reads the mode and the day again under the lease and leaves the guard-health prepare (healthFailures '+hf+'): no mode write, no stop',async()=>{
  const{r,m}=await windowRun({hf});assert.ok(m.trace.includes('RecoverObserved'));leftToPrepare(r,m)});
 for(const field of ['interruptionAt','terminatingAt'])await test('#204 window: the same for a notice ('+field+') recorded on the holder after the run\'s first reads (before: refused under the lease and marked degraded during the boot)',async()=>{
  const{r,m}=await windowRun({hf:null,then:x=>{x.store.get('instance#'+raceSpot)[field]={N:String(x.now-1000)}}});leftToPrepare(r,m)});
 await test('#204 window: a run that read degraded before a prepare\'s FailoverMode reads failover-prep under the lease and leaves that prepare',async()=>{
  const{r,m}=await windowRun({from:'degraded'});assert.ok(m.trace.includes('RecoverObserved'));leftToPrepare(r,m)});
 await test('#204 window bound: a start 60 s inside the 80-minute bound when StablePrepareChoice reads it (after the 60 s stability wait) is still left to the prepare',async()=>{
  const{r,m}=await windowRun({startedAt:x=>x.now-QUIESCE+120000});leftToPrepare(r,m)});
 for(const[hf,ago,why]of[[null,0,'a prepare with no notice and no failure is still moved back (RecoverObserved)'],['1',0,'a holder at one failure is still moved back'],['2',QUIESCE,'a start 60 s past the 80-minute bound when StablePrepareChoice reads it is moved back as before']])
  await test('#204 window unchanged: '+why,async()=>{const{r,m}=await windowRun({hf,...(ago?{startedAt:x=>x.now-ago}:{})});movedBack(r,m)});
 // A re-read that fails on every READ_RETRY attempt takes the failure path every read under the lease already had, the same
 // as ReadHolderRecord failing in that run: Failure, then MarkDegraded (the run's associate dispatch, failover-prep), FAILED.
 const failedRead=async(state,hf)=>{const{r,m}=await windowRun({hf,then:x=>{x.o.failAt=state;x.o.error='States.TaskFailed'}});
  return {status:r.status,error:r.error,failure:m.trace.includes('Failure')&&m.trace.includes('MarkDegraded'),mode:m.store.get('mode').state.S,stops:stops(m),associations:m.calls.filter(x=>x.state==='Associate').length,lease:m.store.has('lock#runtime'),attempts:m.calls.filter(x=>x.state===state).length}};
 await test('#204 window: a re-read failing on every attempt (ReadStableMode, ReadStableDay) ends as a failing ReadHolderRecord does in that run: MarkDegraded, FAILED (alert), no stop, no association, lease released',async()=>{
  const before=await failedRead('ReadHolderRecord',null);
  assert.deepEqual(before,{status:'FAIL',error:'Runtime.Failed',failure:true,mode:'degraded',stops:0,associations:0,lease:false,attempts:3});
  for(const state of ['ReadStableMode','ReadStableDay'])assert.deepEqual(await failedRead(state,'2'),before,state)});
 await test('#204 window unchanged: a prepare that ended degraded before the run took the lease is recovered as before (degraded)',async()=>{
  const{r,m}=await windowRun({then:x=>{x.store.get('mode').state.S='degraded'}});assert.equal(r.status,'PASS');assert.ok(m.trace.includes('SpotActive')&&!m.trace.includes('StablePrepareOwns'),m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'spot-active')});

 await test('#204 static: only a promote-spot (StableIntentChoice, before any read) reads the mode and the day again under the lease (consistent reads), and StablePrepareChoice is Reconcile\'s branch to PrepareOwnsFailover on them, released with no write; every other intent goes on to ReadHolderRecord',async()=>{
  const g=readDoc('origin-guard').States;const owns=g.Reconcile.Choices.filter(c=>c.Next==='PrepareOwnsFailover');assert.equal(owns.length,1);
  assert.equal(g.ReadHolderReady.Next,'StableIntentChoice');assert.deepEqual(g.StableIntentChoice,{Type:'Choice',Choices:[{Condition:"{% $request.intent='promote-spot' %}",Next:'ReadStableMode'}],Default:'ReadHolderRecord'});
  assert.equal(g.ReadStableMode.Next,'ReadStableDay');assert.equal(g.ReadStableDay.Next,'StablePrepareChoice');assert.equal(g.ReadHolderRecord.Next,'StableSkipConfirm');
  assert.deepEqual(g.ReadStableMode.Arguments,{TableName:vars.table_name,Key:{pk:{S:'mode'}},ConsistentRead:true});assert.deepEqual(g.ReadStableDay.Arguments,{TableName:vars.table_name,Key:{pk:{S:'{% $dayKey %}'}},ConsistentRead:true});
  assert.deepEqual(g.ReadStableMode.Catch,g.ReadHolderRecord.Catch);assert.deepEqual(g.ReadStableDay.Retry,g.ReadHolderRecord.Retry);
  const body=owns[0].Condition.slice(3,-3).replace('$mode.state.S','$stableMode.state.S').replaceAll('$tickDay.','$stableDay.');
  assert.deepEqual(g.StablePrepareChoice,{Type:'Choice',Choices:[{Condition:"{% "+body+" %}",Next:'StablePrepareOwns'}],Default:'ReadHolderRecord'});
  assert.equal(g.StablePrepareOwns.Type,'Pass');assert.equal(g.StablePrepareOwns.Next,'Release');assert.equal(g.StablePrepareOwns.Assign,undefined)});
 for(const[label,options,end]of[['a guard-health prepare fails over',{},'failover'],['a prepare with no evidence on the holder keeps a Spot healthy again (spot-recovered)',{hf:null,input:prepareInput,readyFor:86400000,promotion:recoveredPromotion(raceSpot)},'SpotRecovered']])
  await test('#204 the re-read is never a promote-od child\'s: with ReadStableMode failing on every call, '+label,async()=>{
   const{r,m,children}=await prepare({...options,edit:x=>{x.o.failAt='ReadStableMode';x.o.error='States.TaskFailed'}});
   assert.ok(children[0].trace.includes('StableIntentChoice')&&!children[0].trace.includes('ReadStableMode'),children[0].trace.slice(-4).join(','));assert.equal(m.calls.filter(x=>x.state==='ReadStableMode').length,0);
   if(end==='failover')failedOver(r,m);else{ended(r,m,end);assert.equal(m.o.holder,raceSpot);assert.equal(m.o.odState,'stopped')}});
 await test('#204 static: both conditions read the holder record at the threshold of od-standby HealthFailureChoice, and PrepareOwnsFailover writes nothing',async()=>{
  const g=readDoc('origin-guard'),o=readDoc('od-standby');const at=(c,v)=>[...c.matchAll(new RegExp('\\$number\\(\\$'+v+'\\.healthFailures\\.N\\)>=(\\d+)','g'))].map(x=>x[1]);
  const asks=at(o.States.HealthFailureChoice.Choices.find(c=>c.Next.endsWith('RequestHealthFailover')).Condition,'healthRecord');
  const owns=g.States.Reconcile.Choices.filter(c=>c.Next==='PrepareOwnsFailover'),keeps=g.States.StablePromotionPolicy.Choices.filter(c=>c.Next.endsWith('AbortOdMode'));
  assert.deepEqual(asks,['2']);assert.equal(owns.length,1);assert.equal(keeps.length,1);assert.deepEqual(at(owns[0].Condition,'holderRecord'),asks);assert.deepEqual(at(keeps[0].Condition,'holderRecord'),asks);
  assert.ok(keeps[0].Condition.includes('$not(($exists($holderRecord.healthFailures.N) and'));assert.equal(g.States.PrepareOwnsFailover.Type,'Succeed')});
}
// P3-c9. An operator's planned prepare on a Spot holder (F2), and the refresh that raced one (F1). A valid ready# of that Spot
// lets origin-guard move the prepare back to spot-active after it spent a start of the day.
// What a refused prepare or refresh must leave as it was.
export const protectedState=m=>JSON.stringify([['mode','day#2026-10-21','promotion','ready#'+raceSpot,'ready#'+OD,'instance#'+raceSpot].map(k=>m.store.get(k)??null),m.o.holder,m.o.odState,m.o.odPublic,m.o.desired]);
export const plannedSpot=(ago=61000,extra={})=>{const m=raceFixture([readyResult()],{ReadOdPromotion:async x=>{x.child=await guardPromote(x)}},{holder:raceSpot,...extra});m.store.get('ready#'+raceSpot).validUntil={N:String(m.now-ago)};return m};
// `doc`: the od-standby definition of both runs. The refresh reads before the mode moves and takes the lease in the boot wait.
export const refreshRace=async(doc,input,{ready=-61000,notice}={})=>{let release,arrived,refresh;const released=new Promise(r=>{release=r}),atBootstrap=new Promise(r=>{arrived=r}),guards=[];
  const m=raceFixture([readyResult()],{},{holder:raceSpot,...(notice?{instanceRecord:{pk:{S:'instance#'+raceSpot},asg:{S:vars.asg_name},firstInServiceAt:{N:String(fixed-3600000)},interruptionAt:{N:String(fixed-1000)}}}:{})});m.store.get('ready#'+raceSpot).validUntil={N:String(m.now+ready)};
  withHook(m,async(s,x)=>{
   if(['FailoverMode','PlannedFailoverMode'].includes(s)&&!refresh){refresh=replay(doc,m,guardHealth(),1500,'refresh');await atBootstrap}
   else if(s==='Bootstrap'&&refresh&&!m.waited){m.waited=true;arrived();await released}
   else if(s==='PollBoot'&&!m.released){m.released=true;const before=protectedState(m),now=m.now;release();m.refresh=await refresh;m.refreshLast=m.trace.at(-1);m.untouched=protectedState(m)===before;
    for(const make of [y=>odStateEvent(y,'running'),y=>({trigger:'scheduler',scheduledTime:new Date(y.now).toISOString()})]){const w=m.writes.length;await guardRun(m,make(m),'guard-in-wait');guards.push(m.writes.length-w)}m.now=now}
   else if(s==='ReadOdPromotion'&&!m.promoted){m.promoted=true;if(notice)m.o.spotState='shutting-down';await guardPromote(m)}});
  const r=await replay(doc,m,input(m),3000,'operator');return {r,m,guards}};
async function operatorPrepareTests(test){
 const standby=()=>readDoc('od-standby'),OTHER='i-0000000000000000f',dayKey='day#2026-10-21';
 const planned=plannedSpot;
 const run=async(m,input=operatorPrepare(raceSpot),label='operator')=>{const r=await replay(standby(),m,input,3000,label);if(m.hookError)throw m.hookError;return r};
 const snap=protectedState;
 const failedOver=(r,m)=>{assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.store.get('mode').state.S,'od-active');assert.equal(m.o.holder,OD);assert.equal(m.store.get(dayKey).starts.N,'1');assert.equal(m.writes.filter(x=>x.operation==='startInstances').length,1);assert.equal(m.store.has('lock#runtime'),false)};
 // Refused before the lease: BadInput, and no write at all.
 const badInput=async(m,fields)=>{const input=JSON.parse(JSON.stringify(fields));const before=snap(m),r=await run(m,input);assert.equal(r.error,'BadInput',JSON.stringify(input)+' '+m.trace.slice(-3).join(','));assert.equal(m.trace.at(-2),'ActionChoice');noWrites(m);assert.equal(snap(m),before)};
 // Refused under the lease: the run record and the lease are the only writes, and the lease is released.
 const refused=(r,m,before)=>{assert.equal(r.status,'FAIL');assert.equal(r.error,'Runtime.Failed');assert.equal(snap(m),before,'the state is unchanged');assert.deepEqual([...new Set(m.writes.map(x=>x.key??x.operation))].filter(k=>k!=='lock#runtime'&&!k.startsWith('run#')),[],'no other write');assert.equal(m.store.has('lock#runtime'),false,'its lease is released');assert.ok(!m.trace.includes('MarkDegraded')&&!m.trace.includes('RecordStart'))};

 await test('P3-c9 F2: an operator prepare naming the Spot holder, its ready# lapsed, fails over through PlannedFailoverMode with one start',async()=>{
  const m=planned();const r=await run(m);failedOver(r,m);assert.equal(m.child.status,'PASS');assert.ok(m.trace.includes('PlannedFailoverMode')&&!m.trace.includes('FailoverMode')&&!m.trace.includes('RecordHolderLoss'))});
 await test("P3-c9 F2: with no holder ('none') or the stopped On-Demand host as the holder, an operator can still prepare: no Spot ready# is asked for",async()=>{
  for(const[holder,expected]of[['','none'],[OD,OD]]){const m=planned(-300000,{holder});const r=await run(m,operatorPrepare(expected));failedOver(r,m);assert.ok(m.trace.includes('FailoverMode')&&!m.trace.includes('PlannedFailoverMode'),expected)}});

 // Every input that is not exactly an automatic prepare or an operator's. The Spot's ready# is valid here, so an input taken
 // for an automatic prepare would move the mode with it.
 const op=(over={},drop=[])=>{const x={...operatorPrepare(raceSpot),...over};for(const k of drop)delete x[k];return x};
 const child=(machine,state)=>childTime(machine,'MOCK',state);
 for(const[label,input,holder]of[
  ['the action missing',op({},['action'])],['the action missing, with nothing else',op({},['action','expectedHolder'])],['an action of null',op({action:null})],['an unknown action',op({action:'Prepare'})],['an action that is a number',op({action:1})],
  ['the action missing, with another field in its place',op({target:raceSpot},['action'])],['an automatic start with the action missing',{...guardPrepare(),action:undefined}],
  ['a reason of its own (the rehearsals sent one)',op({reason:'rehearsal-failover'})],['the reason of an automatic prepare',op({reason:'guard-signal'})],['a reason of null',op({reason:null})],['a reason that is a number',op({reason:1})],['a reason that is an object',op({reason:{a:1}})],
  ['the reason of an automatic prepare and no holder, not started by its definition',op({reason:'guard-signal'},['expectedHolder'])],
  ['a reason of another type and no holder',op({reason:true},['expectedHolder'])],['an unknown reason and no holder',op({reason:'other',scheduledTime:child('origin-guard','Prepare')},['expectedHolder'])],
  ['an automatic start with a holder',{...guardPrepare(),expectedHolder:raceSpot}],
  ['the reason of one automatic start with the state of another',{...guardPrepare(),reason:'open-missed'}],
  ['no holder',op({},['expectedHolder'])],['an empty holder',op({expectedHolder:''})],['a holder of null',op({expectedHolder:null})],['a holder that is a number',op({expectedHolder:2})],['a holder that is a list',op({expectedHolder:[raceSpot]})],['a holder that is an object',op({expectedHolder:{S:raceSpot}})],
  ['another instance as the holder',op({expectedHolder:OTHER})],['the On-Demand host as the holder while the Spot has the address',op({expectedHolder:OD})],["'none' while the Spot has the address",op({expectedHolder:'none'})],
  ['the Spot while no instance has the address',op(),''],['an empty holder while no instance has the address',op({expectedHolder:''}),''],
  ['a field more',op({target:raceSpot})],['a scheduler trigger',{...op(),trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()}],['a scheduler trigger with no action',{trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()}]])
  await test('P3-c9 F2 input refused with no write: '+label,()=>badInput(planned(-300000,holder===undefined?{}:{holder}),input));

 // The proof, judged in the transaction that moves the mode; edited at every attempt, as a retry 1 s later judges it again.
 const proof=(edit)=>withHook(planned(),async(s,x)=>{if(s==='PlannedFailoverMode'){edit(x,x.store.get('ready#'+raceSpot)??{});x.before=snap(x)}});
 for(const[label,edit]of[
  ['no ready# of the Spot',x=>x.store.delete('ready#'+raceSpot)],['a ready# naming another instance',(x,r)=>{r.instanceId={S:OTHER}}],['a ready# with no instanceId',(x,r)=>{delete r.instanceId}],['an instanceId of another type',(x,r)=>{r.instanceId={N:'1'}}],
  ['a ready# with no validUntil',(x,r)=>{delete r.validUntil}],['a validUntil in the past stored as a string',(x,r)=>{r.validUntil={S:String(x.now-61000)}}],['a validUntil that is a boolean',(x,r)=>{r.validUntil={BOOL:false}}],
  ['a validUntil of this very millisecond',(x,r)=>{r.validUntil={N:String(x.now)}}],['a validUntil one millisecond ahead',(x,r)=>{r.validUntil={N:String(x.now+1)}}],['a ready# renewed after the operator checked it',(x,r)=>{r.validUntil={N:String(x.now+600000)}}]])
  await test('P3-c9 F2 refused in the transaction, nothing moved: '+label,async()=>{const m=proof(edit);const r=await run(m);refused(r,m,m.before);
   const caught=m.caught.find(c=>c.state==='PlannedFailoverMode');assert.deepEqual([caught.next,caught.errorOutput.Error,caught.errorOutput.Cause],['ReadPeerMode','DynamoDb.TransactionCanceledException',cancelCause(['None','None','None','ConditionalCheckFailed'])],'only the proof refused it')});
 await test('P3-c9 F2 boundary: a validUntil one millisecond ago passes',async()=>{const m=proof((x,r)=>{r.validUntil={N:String(x.now-1)}});failedOver(await run(m),m)});

 // The holder, after the input check.
 for(const[label,holder]of[['another Spot',OTHER],['the On-Demand host',OD],['no instance','']])
  await test('P3-c9 F2: the address moved to '+label+' before the lease: refused at PlannedHolderChoice, nothing moved',async()=>{
   const m=planned();withHook(m,async(s,x)=>{if(s==='Bootstrap'&&!x.edited){x.edited=true;x.o.holder=holder;x.before=snap(x)}});const r=await run(m);refused(r,m,m.before);assert.ok(m.trace.includes('PlannedHolderChoice')&&!m.trace.includes('PlannedFailoverMode'))});
 await test('P3-c9 F2: the address read under the lease failing on every attempt ends Failed, nothing moved',async()=>{const m=planned();m.o.failAt='ReadPlannedHolder';const before=snap(m);refused(await run(m),m,before);assert.equal(m.calls.filter(x=>x.state==='ReadPlannedHolder').length,3)});
 await test('P3-c9 F2: an operator prepare that loses to a prepare already recorded ends prepare-owned-by-peer, as before',async()=>{const m=planned();withHook(m,async(s,x)=>{if(s==='PlannedFailoverMode'&&!x.edited){x.edited=true;preparing(x,x.now)}});ended(await run(m),m,'PrepareOwnedByPeer');assert.equal(m.store.has('lock#runtime'),false)});
 await test('P3-c9 F2: an operator prepare that fails after it moved the mode still cleans up as its owner',async()=>{const m=planned(61000,{failAt:'SetDesiredSha'});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(m.store.has('lock#runtime'),false)});

 // The automatic prepares, each with the input its own definition produced in a replay, and with the Spot's ready# valid.
 const requests=async()=>{const sentBy=async(m,r)=>{await r(m);const x=m.writes.filter(w=>w.operation==='startExecution'&&JSON.parse(w.args.Input).action==='prepare').map(w=>JSON.parse(w.args.Input));assert.equal(x.length,1);return x[0]};
  const now=Date.parse('2026-10-21T22:15:00.000Z'),off=armMode();off.scope.S='production';delete off.armedUntil;const twice=failingRefresh(null);twice.store.set('instance#'+raceSpot,{...twice.store.get('instance#'+raceSpot),pk:{S:'instance#'+raceSpot},healthFailures:{N:'1'}});
  return [['guard-signal',await sentBy(guardNotice(),noticeRun)],['health-failed-twice',await sentBy(twice,m=>replay(standby(),m,guardHealth(),1500))],
   ['open-missed',await sentBy(fixture({now,mode:off,spotNeverReady:true}),m=>replay(readDoc('day-open'),m,{trigger:'scheduler',scheduledTime:new Date(now).toISOString()},1500))]]};
 await test('P3-c9: the three automatic prepares and the event runs move the mode with a valid ready# of the Spot, as before',async()=>{
  const inputs=[...await requests()];assert.deepEqual(inputs.map(([reason,x])=>[reason,Object.keys(x).sort().join()]),inputs.map(([,x])=>[x.reason,'action,reason,scheduledTime,trigger']));
  const events=[['interruption',guardSignal(planned(),'EC2 Spot Instance Interruption Warning')],['terminate',{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-terminate',source:'aws.autoscaling','detail-type':'EC2 Instance-terminate Lifecycle Action',detail:{AutoScalingGroupName:vars.asg_name,EC2InstanceId:raceSpot}}}]];
  for(const[label,input]of[...inputs,...events]){const m=planned(-300000,{});m.o.midHook=(before=>async(s,x)=>{if(s==='ReadOdPromotion')x.o.spotState='shutting-down';await before(s,x)})(m.o.midHook);const r=await run(m,input);failedOver(r,m);assert.ok(m.trace.includes('FailoverMode')&&!m.trace.includes('ReadPlannedHolder'),label);assert.equal(m.trace.includes('RecordHolderLoss'),input.trigger==='event',label)}});

 // F1. A refresh that read spot-active, then met a prepare: it takes the lease in the boot wait. Before, it wrote a ready# there
 // and the next origin-guard run moved the prepare back.
 const race=async(input,options={})=>{const x=await refreshRace(standby(),input,options);if(x.m.hookError)throw x.m.hookError;return x};
 await test('P3-c9 F1: a refresh that read spot-active before an operator prepare moved the mode is refused at its fence: FAILED, nothing sent to the host, no ready#, and the prepare completes',async()=>{
  const{r,m,guards}=await race(()=>operatorPrepare(raceSpot));failedOver(r,m);assert.equal(m.refresh.status,'FAIL');assert.equal(m.refresh.error,'Runtime.Failed');assert.ok(m.trace.includes('ClassifyRefreshFence')&&m.trace.includes('SupersededChoice')&&!m.trace.includes('ReleaseRefreshSuperseded'));
  assert.equal(m.untouched,true);assert.equal(sent(m,'RefreshSpotSmoke'),0);assert.deepEqual(guards,[0,0],'the runs in the boot wait write nothing');assert.ok(!m.trace.includes('SpotActive')&&!m.trace.includes('AbortOdMode'))});
 await test('P3-c9 F1: the same refresh under a holder-loss prepare still ends refresh-superseded, with no alert (#152)',async()=>{
  const{r,m}=await race(x=>guardSignal(x,'EC2 Spot Instance Interruption Warning'),{ready:300000,notice:true});failedOver(r,m);assert.equal(m.refresh.status,'PASS');assert.equal(m.refreshLast,'RefreshSuperseded');assert.equal(m.untouched,true);assert.equal(sent(m,'RefreshSpotSmoke'),0)});
 await test('P3-c9 F1: the mode moved after the smoke passed: the proof and the count are refused too, no ready# is written',async()=>{
  const m=raceFixture([readyResult()],{},{holder:raceSpot});m.store.get('ready#'+raceSpot).validUntil={N:String(m.now-61000)};const ready=JSON.stringify(m.store.get('ready#'+raceSpot));withHook(m,async(s,x)=>{if(s==='RefreshSpotAttest'&&!x.moved){x.moved=true;preparing(x,x.now)}});
  const r=await replay(standby(),m,guardHealth(),1500,'refresh');assert.equal(r.status,'FAIL');assert.equal(JSON.stringify(m.store.get('ready#'+raceSpot)),ready);assert.equal(m.store.get('mode').state.S,'failover-prep');assert.equal(m.store.has('lock#runtime'),false)});
 await test('P3-c9 F1: in spot-active a refresh is unchanged: the smoke, a new ready#, the count reset',async()=>{const m=raceFixture([readyResult()],{},{holder:raceSpot});m.store.get('ready#'+raceSpot).validUntil={N:String(m.now-61000)};const r=await replay(standby(),m,guardHealth(),1500,'refresh');
  assert.equal(r.status,'PASS',m.trace.slice(-4).join(','));assert.ok(Number(m.store.get('ready#'+raceSpot).validUntil.N)>m.now);assert.equal(m.store.get('instance#'+raceSpot).healthFailures.N,'0')});
 await test('P3-c9 F1 + F2: a refresh that finished between the check of the operator and the lease renews the ready#: the prepare is refused, spot-active and the starts are kept',async()=>{
  const m=planned();withHook(m,async(s,x)=>{if(s==='Bootstrap'&&!x.inner){x.inner=true;assert.equal((await replay(standby(),x,guardHealth(),1500,'refresh')).status,'PASS');x.before=snap(x);x.writes.length=0}});
  const r=await run(m);refused(r,m,m.before);assert.equal(m.store.get('mode').state.S,'spot-active');assert.equal(m.store.get(dayKey)?.starts,undefined)});

 await test('P3-c9 static: only the three child starts of the definitions and an operator input reach PrepareGate; PlannedFailoverMode is FailoverMode with one more check; both refresh writes are fenced on spot-active',()=>{
  const starts=[];for(const name of names)for(const[n,s]of Object.entries(readDoc(name).States))if(s.Resource?.endsWith(':startExecution')&&s.Arguments.Input.includes('"action":"prepare"')){assert.ok(s.Arguments.Input.includes("'manual-' & $states.context.Execution.Id & '-"+n+"'"),n);starts.push([name,s.Arguments.Input.match(/"reason":"([^"]+)"/)[1],n])}
  assert.deepEqual(starts,[['day-open','open-missed','OpenMissed'],['origin-guard','guard-signal','Prepare'],['od-standby','health-failed-twice','RequestHealthFailover']]);
  const s=standby().States,gate=s.ActionChoice.Choices.find(c=>c.Next==='PrepareGate').Condition;assert.equal(s.ActionChoice.Default,'BadInput');for(const[,reason,state]of starts)assert.ok(gate.includes("$request.reason='"+reason+"' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-"+state+'$/)'),reason);assert.equal(gate.split('$request.reason=').length-1,3);
  const a=clone(s.FailoverMode),b=clone(s.PlannedFailoverMode),extra=b.Arguments.TransactItems.pop();b.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='lock#runtime').Update.ExpressionAttributeValues[':label'].S='FailoverMode';assert.deepEqual(b,a);
  assert.deepEqual(extra,{ConditionCheck:{TableName:vars.table_name,Key:{pk:{S:"{% 'ready#' & $request.expectedHolder %}"}},ConditionExpression:'instanceId = :expected AND validUntil < :now',ExpressionAttributeValues:{':expected':{S:'{% $request.expectedHolder %}'},':now':{N:'{% $string($millis()) %}'}}}});
  for(const n of ['FenceRefreshSpotSmoke','RefreshSpotAttest','ResetHealthFailures','RecordHealthFailure']){const mode=s[n].Arguments.TransactItems.find(x=>x.ConditionCheck?.Key.pk.S==='mode').ConditionCheck;assert.ok(mode.ConditionExpression.includes('#state IN (:s0)')&&mode.ExpressionAttributeValues[':s0'].S==='spot-active',n)}
  assert.ok(s.Supervision.Choices.find(c=>c.Next==='RefreshSpotPath').Condition.includes("$mode.state.S='spot-active'"));assert.ok(!s.PrepareGate.Choices.some(c=>c.Next==='PrepareOwnedByPeer'&&c.Condition.includes('expectedHolder')))});
}
// #205 (P3-c8). Every Spot attestation sets the holder record's healthFailures to 0 with its ready#. Before, only a passing refresh
// did: a count from before a failback or the morning asked for a prepare on the next single failure, and origin-guard read it as
// a failing holder (HOLDER_HEALTH_FAILED).
export const spotAttestations={
 AttestSpot:{name:'day-open',make:()=>fixture(),input:()=>({trigger:'manual',scheduledTime:'manual-open'}),target:SPOT},
 RefreshReadyAttest:{name:'day-open',make:()=>{const md=armMode();md.scope.S='production';delete md.armedUntil;return fixture({now:Date.parse('2026-10-21T22:15:00.000Z'),mode:md})},input:m=>({trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()}),target:SPOT},
 AttestFailback:{name:'od-standby',make:()=>failbackParent('Never').m,input:()=>failbackParentInput(),target:SPOT}};
const failuresOf=(m,id)=>m.store.get('instance#'+id)?.healthFailures?.N;
const countTo=(m,id,n)=>{const key='instance#'+id;m.store.set(key,{...(m.store.get(key)??{pk:{S:key}}),healthFailures:{N:String(n)}})};
// The attestation run with `left` failures on the record when it writes, and what the record and the ready# hold right after it.
export const attestRun=async(state,left,{doc,edit=()=>{}}={})=>{const c=spotAttestations[state],m=c.make();let next=false;m.after=undefined;
 withHook(m,async(s,x)=>{if(next&&!m.after)m.after={count:failuresOf(x,c.target),ready:x.store.has('ready#'+c.target),record:clone(x.store.get('instance#'+c.target))};if(s===state&&!x.attempt){countTo(x,c.target,left);x.store.delete('ready#'+c.target);edit(x);next=true}else if(s===state)edit(x)});
 const r=await replay(doc??readDoc(c.name),m,c.input(m),3000,'attest');return {r,m}};
// One failed refresh of the Spot holder after the attestation, on the same store.
export const failOnce=async(m,label,doc=readDoc('od-standby'))=>{m.o.commandFailAt=['RefreshSpotSmoke'];const from=m.writes.length;const r=await replay(doc,m,{...guardHealth(),scheduledTime:'manual-guard-'+label},1500,label);delete m.o.commandFailAt;return {r,prepares:preparesSent(m,from)}};
async function healthResetTests(test){
 for(const state of Object.keys(spotAttestations))for(const left of [1,2,3])
  await test('#205 '+state+' with '+left+' failure(s) left from before: 0 with the new ready#, and one failed refresh after it records 1 and asks for no prepare',async()=>{
   const{r,m}=await attestRun(state,left);assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(m.after.count,'0');assert.equal(m.after.ready,true);assert.equal(m.o.holder,SPOT);
   const one=await failOnce(m,'one');assert.equal(one.r.status,'FAIL');assert.equal(failuresOf(m,SPOT),'1');assert.equal(one.prepares,0);
   const two=await failOnce(m,'two');assert.equal(failuresOf(m,SPOT),'2');assert.equal(two.prepares,1,'two in a row still ask for a prepare')});
 for(const[state,step]of[['AttestSpot','PromoteSpot'],['AttestFailback','FailbackMode']])await test('#205 '+state+': the other fields of the record are kept',async()=>{
  const{m}=await attestRun(state,2,{edit:x=>{const r=x.store.get('instance#'+SPOT);r.rebalanceAt={N:'1'};r.asg={S:vars.asg_name}}});assert.ok(m.trace.includes(step));
  assert.deepEqual([m.after.record.rebalanceAt,m.after.record.asg,!!m.after.record.firstInServiceAt],[{N:'1'},{S:vars.asg_name},true])});
 for(const state of Object.keys(spotAttestations))await test('#205 '+state+' refused (its lease lost): neither the ready# nor the count is written',async()=>{
  const{r,m}=await attestRun(state,2,{edit:x=>foreignLease(x,600000)});assert.equal(r.status,'FAIL');assert.equal(failuresOf(m,SPOT),'2');assert.equal(m.store.has('ready#'+SPOT),false)});
 await test('#205 the morning wait: a refresh that fails between the opening and the 07:55 proof counts 1, the proof sets 0',async()=>{
  const c=spotAttestations.RefreshReadyAttest,m=c.make();let inner=false;withHook(m,async(s,x)=>{if(s==='RefreshSnapshot'&&!inner){inner=true;const now=x.now,f=await failOnce(x,'morning');x.now=now;assert.equal(f.r.status,'FAIL');assert.equal(failuresOf(x,SPOT),'1')}});
  const r=await replay(readDoc('day-open'),m,c.input(m),3000,'open');assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.ok(inner);assert.equal(failuresOf(m,SPOT),'0')});
 // The case of the issue: a Spot that failed twice was replaced, passed again and got the address back; then a manual prepare.
 await test('#205 after a real failback of a Spot that had failed twice, the promote-od child of a prepare with no evidence keeps that Spot (spot-recovered), not the On-Demand host',async()=>{
  const{r:back,m}=await attestRun('AttestFailback',2);assert.equal(back.status,'PASS');assert.equal(m.o.holder,SPOT);assert.equal(m.o.odState,'stopped');
  m.o.invocations={OdReadinessRead:[readyResult()],OdEndToEndRead:[readyResult()]};m.o.childNoChange=true;let child;m.store.set('promotion',recoveredPromotion(SPOT,m.now-1900000));m.store.get('ready#'+SPOT).validUntil={N:String(m.now+600000)};
  withHook(m,async(s,x)=>{if(s==='ReadOdPromotion'&&!child){const from=x.trace.length;await guardPromote(x);child=x.trace.slice(from);if(child.includes('AbortOdMode'))await stopChild(x)}});
  const r=await replay(readDoc('od-standby'),m,prepareInput(),3000,'prepare');ended(r,m,'SpotRecovered');assert.ok(child.includes('AbortOdMode'),child.slice(-4).join(','));assert.equal(m.o.holder,SPOT)});
 await test('#205 static: the three Spot attestations of day-open and the failback carry the reset, the On-Demand ones do not, and nothing else sets or adds to the count',()=>{
  const sets=[],attests=[];for(const name of names)for(const[n,s]of Object.entries(readDoc(name).States)){const tx=s.Arguments?.TransactItems??[];
   if(tx.some(x=>x.Put?.Item.pk.S.includes("'ready#'")))attests.push(name+'/'+n);
   for(const x of tx)if(x.Update?.UpdateExpression.includes('healthFailures'))sets.push([name+'/'+n,x.Update.UpdateExpression,Object.values(x.Update.ExpressionAttributeValues)[0].N,x.Update.Key.pk.S,x.Update.ConditionExpression])}
  const key="{% 'instance#' & $target %}";
  assert.deepEqual(sets,[['day-open/AttestSpot','SET healthFailures=:none','0',key,undefined],['day-open/RefreshReadyAttest','SET healthFailures=:none','0',key,undefined],['od-standby/AttestFailback','SET healthFailures=:none','0',key,undefined],
   ['od-standby/ResetHealthFailures','SET healthFailures=:zero','0',key,undefined],['od-standby/RecordHealthFailure','ADD healthFailures :one','1',key,undefined]]);
  assert.deepEqual(attests.sort(),['day-open/AttestSpot','day-open/MorningOdAttestation','day-open/RefreshReadyAttest','od-standby/AttestFailback','od-standby/AttestOd','od-standby/RefreshOdAttestation','od-standby/RefreshSpotAttest','od-standby/SuperviseOdAttestation'])});
}
// #214 (P3-c8). 2026-12-22 16:05: a duplicate prepare read the mode before the other prepare moved it and the day after that prepare
// recorded the third start. `at` is the read of the duplicate before which the other prepare runs, `starts` the day's count it leaves.
export const lateDay=({starts=3,at='ReadDay',edit=()=>{},startedAt=x=>x.now,extra={}}={})=>{const m=raceFixture([readyResult()],{},{holder:raceSpot,...extra});
 return withHook(m,async(s,x)=>{if(s===at&&!x.attempt&&!x.moved){x.moved=true;preparing(x,startedAt(x));x.store.get('day#2026-10-21').starts.N=String(starts);edit(x)}})};
// The same day with no other prepare: `ago` since its last start, the mode never moved.
export const spentDay=({starts=3,ago=1800000,extra={}}={})=>{const m=raceFixture([readyResult()],{},{holder:raceSpot,...extra});m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(m.now-ago)},odDeadline:{N:String(m.now+7200000)},starts:{N:String(starts)}});return m};
export const duplicatePrepares={
 'guard-signal':()=>guardPrepare(),
 "event run's own":m=>guardSignal(m,'EC2 Spot Instance Interruption Warning'),
 'health-failed-twice':()=>({trigger:'manual',scheduledTime:childTime('od-standby','MOCK','RequestHealthFailover'),action:'prepare',reason:'health-failed-twice'})};
async function prepareGateRereadTests(test){
 const run=(m,input=guardPrepare())=>replay(readDoc('od-standby'),m,input,1500,'duplicate');
 const peer=(r,m)=>{ended(r,m,'PrepareOwnedByPeer');assert.deepEqual(m.trace.slice(-4),['PrepareGate','ReadGateMode','GatePeerChoice','PrepareOwnedByPeer']);noWrites(m);assert.equal(m.store.has('lock#runtime'),false)};
 const refused=(r,m,last)=>{assert.equal(r.status,'FAIL');assert.equal(r.error,'Runtime.Failed');assert.equal(m.trace.at(-2),last,m.trace.slice(-4).join(','));noWrites(m);assert.ok(!m.trace.includes('Bootstrap'))};
 for(const[label,input]of Object.entries(duplicatePrepares))await test('#214 12-22 16:05 replay: the '+label+' prepare reads spot-active, then the third start of the day: the mode is read again and it ends prepare-owned-by-peer with no write',async()=>{const m=lateDay();peer(await run(m,input(m)),m);assert.equal(m.store.get('day#2026-10-21').starts.N,'3')});
 await test('#214 the same order for an operator prepare, and from degraded',async()=>{let m=lateDay();peer(await run(m,operatorPrepare(raceSpot)),m);m=lateDay();m.store.get('mode').state.S='degraded';peer(await run(m),m)});
 for(const starts of [1,2])await test('#214 the same order with '+starts+' start(s) of the day: the gate passes, FailoverMode refuses, and it ends prepare-owned-by-peer with the lease released and nothing started',async()=>{
  const m=lateDay({starts});const r=await run(m);ended(r,m,'PrepareOwnedByPeer');assert.ok(m.trace.includes('FailoverMode')&&m.trace.includes('ReleasePeerPrepare')&&!m.trace.includes('ReadGateMode'));assert.deepEqual(awsWrites(m),[]);assert.equal(m.store.has('lock#runtime'),false);assert.equal(m.store.get('day#2026-10-21').starts.N,String(starts));assert.equal(m.store.get('mode').state.S,'failover-prep')});
 for(const starts of [1,2,3])for(const od of ['pending','running'])await test('#214 the other prepare moved before the host was read ('+od+', '+starts+' start(s)): prepare-owned-by-peer with no write (before: Failed)',async()=>{const m=lateDay({starts,at:'ReadInstances',edit:x=>{x.o.odState=od}});peer(await run(m),m)});

 // With no other prepare the refusals stay: the third start is the last of the day.
 await test('#214 the day spent, the last start 30 minutes ago and no other prepare: the mode is read again and it ends Failed with no write',async()=>{const m=spentDay();refused(await run(m),m,'GatePeerChoice')});
 await test('#214 the day spent, the last start past the orphan window, or none recorded: refused at PrepareGate, the mode not read again',async()=>{let m=spentDay({ago:QUIESCE});refused(await run(m),m,'PrepareGate');m=spentDay();delete m.store.get('day#2026-10-21').odStartedAt;refused(await run(m),m,'PrepareGate')});
 await test('#214 the window: a start one millisecond inside it reads the mode again',async()=>{const m=spentDay({ago:QUIESCE-1});refused(await run(m),m,'GatePeerChoice')});
 for(const[label,extra]of[['standby-hold',{hold:true}],['the database not available',{dbStatus:'stopped'}],['the On-Demand host running with the mode not moved',{odState:'running'}]])
  await test('#214 '+label+' with a start in the window and no other prepare still ends Failed with no write',async()=>{const m=spentDay({starts:1,extra});refused(await run(m),m,'GatePeerChoice')});
 for(const[label,edit]of[
  ...['off','spot-active','od-active','failback','day-close','degraded'].map(s=>['the mode read again is '+s,x=>{x.store.get('mode').state.S=s}]),
  ['the approval changed',x=>{x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'}],['the arming is withdrawn',x=>{x.store.get('mode').enabled.BOOL=false}],['the scope changed',x=>{x.store.get('mode').scope.S='rehearsal'}],['the mode item is gone',x=>{x.store.delete('mode')}]])
  await test('#214 not a peer: '+label+': Failed with no write',async()=>{const m=lateDay({edit});refused(await run(m),m,'GatePeerChoice')});
 await test('#214 not a peer: a rehearsal armed until another time: Failed with no write; the same arming is a peer',async()=>{
  const rehearsal=()=>({mode:{...armMode(),state:{S:'spot-active'}}});let m=lateDay({extra:rehearsal(),edit:x=>{x.store.get('mode').armedUntil.S=new Date(fixed+3000000).toISOString()}});refused(await run(m),m,'GatePeerChoice');m=lateDay({extra:rehearsal()});peer(await run(m),m)});
 await test('#214 a start of the other prepare past the window when the gate reads it is refused at PrepareGate',async()=>{const m=lateDay({startedAt:x=>x.now-QUIESCE});refused(await run(m),m,'PrepareGate')});
 await test('#214 the second read failing on every attempt ends Failed with no write and no lease',async()=>{const m=lateDay({extra:{failAt:'ReadGateMode'}});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(m.calls.filter(x=>x.state==='ReadGateMode').length,3);noWrites(m);assert.ok(!m.trace.includes('PrepareOwnedByPeer'))});
 await test('#214 requests that are not a prepare never read it: a rebalance recommendation and an event the rule cannot deliver',async()=>{
  let m=lateDay();const r=await run(m,guardSignal(m,'EC2 Instance Rebalance Recommendation'));ended(r,m,'EventIgnored');noWrites(m);
  m=lateDay();refused(await run(m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-forged',source:'aws.evil','detail-type':'EC2 Spot Instance Interruption Warning',detail:{'instance-id':raceSpot}}}),m,'PrepareGate')});
 await test('#214 static: the second read is a consistent read of the mode reached only from the last choice of PrepareGate; its decision is PeerPrepareChoice on the day already read; no prepare starts from it',()=>{
  const s=readDoc('od-standby').States,into=n=>Object.entries(s).filter(([,x])=>[x.Next,x.Default,...(x.Choices??[]).map(c=>c.Next),...(x.Catch??[]).map(c=>c.Next)].includes(n)).map(([k])=>k);
  assert.deepEqual(into('ReadGateMode'),['PrepareGate']);assert.deepEqual(into('GatePeerChoice'),['ReadGateMode']);assert.deepEqual(s.PrepareGate.Choices.map(c=>c.Next),['PreparePath','EventIgnored','PrepareOwnedByPeer','ReadGateMode']);assert.equal(s.PrepareGate.Default,'Failed');
  assert.deepEqual(s.ReadGateMode.Arguments,{TableName:vars.table_name,Key:{pk:{S:'mode'}},ConsistentRead:true});assert.deepEqual(s.ReadGateMode.Catch,s.ReadPeerMode.Catch);
  assert.deepEqual(s.GatePeerChoice,{Type:'Choice',Choices:[{Condition:s.PeerPrepareChoice.Choices[0].Condition.replaceAll('$peerMode','$gateMode').replaceAll('$peerDay','$day'),Next:'PrepareOwnedByPeer'}],Default:'Failed'})});
}
// #213 (P3-c8). A minor version upgrade of the database: day-open waits for `upgrading` inside its bounds, found before the start or
// entered after it. Every other workflow keeps what it did, pinned here.
async function minorUpgradeTests(test){
 const open=(m,key='manual-upgrade-open')=>replay(readDoc('day-open'),m,{trigger:'manual',scheduledTime:key},1500,'open');
 const count=(m,operation)=>m.writes.filter(x=>x.operation===operation).length,mode=m=>m.store.get('mode').state.S;
 const refused=(r,m,polls)=>{assert.equal(r.status,'FAIL');assert.equal(rdsPolls(m),polls);assert.equal(count(m,'startDBInstance'),1);assert.equal(count(m,'setDesiredCapacity'),0);assert.equal(mode(m),'off')};
 const opened=(r,m,polls)=>{assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.equal(rdsPolls(m),polls);assert.equal(count(m,'startDBInstance'),1);assert.equal(mode(m),'spot-active');assert.equal(m.o.holder,SPOT);assert.equal(m.store.has('lock#runtime'),false)};
 await test('#213 the upgrade enters after the start of day-open, with the backup RDS takes after it: polled again, one start, opened at available',async()=>{const m=rdsStart(['starting','upgrading','upgrading','backing-up','available']);opened(await open(m),m,5)});
 for(const status of ['upgrade-failed','stopping','modifying','rebooting','maintenance','failed'])await test('#213 upgrading, then '+status+': fails at once with no capacity',async()=>{const m=rdsStart(['upgrading',status,'available']);refused(await open(m),m,2);assert.equal(m.store.has('lock#runtime'),false)});
 for(const[label,edit]of[['the arming is withdrawn',m=>{m.store.get('mode').enabled.BOOL=false}],['maintenance starts',m=>{m.store.set('maintenance',{pk:{S:'maintenance'}})}],['the lease is lost',m=>{m.store.get('lock#runtime').owner.S='FOREIGN'}]])
  await test('#213 '+label+' during the wait for the upgrade: nothing is opened',async()=>{const m=rdsStart(['upgrading','upgrading','available'],{onPoll:async(n,x)=>{if(n===2)edit(x)}});refused(await open(m),m,3)});
 await test('#213 a second open while the first waits for the upgrade takes no lease and writes nothing',async()=>{
  const m=rdsStart(['upgrading','available'],{onPoll:async(n,x)=>{if(n!==1)return;const now=x.now,before=x.writes.length;x.inner=true;x.o.dbStatus='upgrading';const r=await open(x,'manual-upgrade-second');x.inner=false;assert.equal(r.status,'FAIL');assert.equal(x.writes.length,before);x.now=now}});opened(await open(m),m,2)});
 for(const status of ['upgrading','maintenance','modifying','rebooting','upgrade-failed'])await test('#213 found '+status+' before any start: refused at NightGate with no write, as before',async()=>{const m=fixture({dbStatus:status});const r=await open(m);assert.equal(r.status,'FAIL');assert.equal(m.trace.at(-2),'NightGate');noWrites(m);assert.equal(rdsPolls(m),0)});

 // The other workflows during an upgrade, unchanged.
 const day=(extra={})=>raceFixture([readyResult()],{},{holder:raceSpot,dbStatus:'upgrading',...extra});
 await test('#213 ready-check during an upgrade: Failed (alert), no write',async()=>{const m=day();const r=await replay(readDoc('ready-check'),m,{trigger:'manual',scheduledTime:'manual-ready'});assert.equal(r.status,'FAIL');assert.equal(m.trace.at(-2),'ReadyChoice');noWrites(m)});
 await test('#213 od-standby during an upgrade: no prepare starts, for an interruption, a guard-signal, a health failover or an operator; the mode, the day and the On-Demand host are untouched',async()=>{
  for(const[label,input]of[...Object.entries(duplicatePrepares),['operator',()=>operatorPrepare(raceSpot)]]){const m=day();const r=await replay(readDoc('od-standby'),m,input(m),1500);assert.equal(r.status,'FAIL',label);assert.equal(m.trace.at(-2),'PrepareGate',label);noWrites(m);assert.equal(m.o.odState,'stopped')}});
 await test('#213 origin-guard during an upgrade: the notice is recorded and its prepare is asked for as before; od-standby refuses that prepare',async()=>{
  const m=day();const r=await noticeRun(m);assert.equal(r.status,'PASS');assert.ok(m.store.get('instance#'+raceSpot).interruptionAt);assert.equal(preparesSent(m),1);assert.equal(m.store.get('mode').state.S,'spot-active')});
 await test('#213 origin-guard during an upgrade: a degraded On-Demand holder is stopped, one serving in od-active is not',async()=>{
  const asked=async mode=>{const m=orphanFixture(600000,{holder:OD,dbStatus:'upgrading',spots:[raceSpot],desired:1});m.store.get('mode').state.S=mode;m.store.set('ready#'+OD,{...ATTESTED(OD),validUntil:{N:String(m.now+500000)}});const r=await guardRun(m,reconcile(m),'tick');assert.equal(r.status,'PASS');return m.writes.filter(x=>x.operation==='startExecution').map(x=>JSON.parse(x.args.Input).action)};
  assert.deepEqual([await asked('degraded'),await asked('od-active')],[['stop'],['supervise']])});
 await test('#213 day-close while the database upgrades: the hosts are closed, the database is waited for until 22:45, then Failed (alert) and degraded; one that stops in time ends off',async()=>{
  const now=Date.parse('2026-10-21T13:00:00.000Z'),close=async statuses=>{let n=0;const m=withHook(closeFixture({now,dbStatus:'upgrading'}),async(s,x)=>{if(s==='ReadNightRds'&&!x.attempt)x.o.dbStatus=statuses[Math.min(n++,statuses.length-1)]});const r=await runClose(m,'close');return {r,m}};
  const{r,m}=await close(['upgrading']);assert.equal(r.status,'FAIL');assert.equal(m.store.get('mode').state.S,'degraded');assert.equal(m.o.odState,'stopped');assert.equal(m.o.desired,0);assert.equal(m.writes.filter(x=>x.operation==='stopDBInstance').length,0);assert.ok(m.now>=Date.parse('2026-10-21T13:45:00.000Z')&&m.now<Date.parse('2026-10-21T13:47:00.000Z'),new Date(m.now).toISOString());
  const ok=await close(['upgrading','upgrading','available','stopping']);assert.equal(ok.r.status,'PASS',ok.m.trace.slice(-5).join(','));assert.equal(ok.m.store.get('mode').state.S,'off')});
}
// #220. An operator's stop names the holder of the address, as an operator's prepare does, and never stops the On-Demand host while
// that host holds it. The stops origin-guard starts keep their path and their writes, whoever holds the address.
export const runningOd=(state='degraded',holder=raceSpot,extra={})=>{const m=raceFixture([],{},{odState:'running',odPublic:true,holder,...extra});m.store.get('mode').state.S=state;return m};
export const STOP_PATH=['ActionChoice','BootstrapStop','BootstrapGate','Bootstrap','PathChoice','ReadStopMode','StopModeChoice','FenceStopOd','StopOd','WaitStopped','ReadStopped','StoppedChoice','FenceEnsurePublicOff','EnsurePublicOff','Release','EndChoice','Done'];
async function operatorStopTests(test){
 const doc=readDoc('od-standby'),OTHER='i-0000000000000000f',mode=m=>m.store.get('mode').state.S,from=(m,state)=>m.trace.slice(m.trace.lastIndexOf(state));
 const run=(m,input,label='stop')=>replay(doc,m,input,1500,label);
 const snap=m=>JSON.stringify([['mode','day#2026-10-21','promotion','ready#'+raceSpot,'ready#'+OD].map(k=>m.store.get(k)??null),m.o.holder,m.o.odState,m.o.odPublic,m.o.desired]);
 const outside=m=>m.writes.map(x=>x.operation).filter(x=>!x.startsWith('ddb:'));
 const stopped=(r,m,state,holder)=>{assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));assert.deepEqual([m.o.odState,m.o.odPublic,m.o.holder,mode(m),m.store.has('lock#runtime')],['stopped',false,holder,state,false]);assert.deepEqual(outside(m),['stopInstances','modifyNetworkInterfaceAttribute'])};
 // What origin-guard sends stops the host as before, with the On-Demand host as the holder too (degraded). #222 adds the second read
 // of the mode, and the three modes of a failover are below.
 for(const reason of ['guard-signal','spot-recovered'])for(const state of ['spot-active','degraded','off','day-close'])for(const[label,holder]of[['the Spot',raceSpot],['the On-Demand host',OD],['no instance','']])
  await test('#220 the automatic stop '+reason+' in '+state+' with '+label+' holding the address: the same writes as before',async()=>{const m=runningOd(state,holder);const r=await run(m,guardStopAt('MOCK',reason));stopped(r,m,state,holder);assert.deepEqual(from(m,'ActionChoice'),STOP_PATH)});
 await test('#220 the inputs origin-guard really sends pass: StopStray from a tick, StopPreparedOd from an aborted promotion',async()=>{
  const sentBy=(m,state)=>{const x=m.writes.filter(w=>w.operation==='startExecution').map(w=>JSON.parse(w.args.Input)).filter(i=>i.action==='stop');assert.equal(x.length,1);assert.ok(x[0].scheduledTime.endsWith('-'+state),x[0].scheduledTime);return x[0]};
  const stray=runningOd('degraded',OD);assert.equal((await guardRun(stray,reconcile(stray),'tick')).status,'PASS');
  const kept=runningOd('failover-prep');kept.store.get('ready#'+raceSpot).validUntil={N:String(kept.now+500000)};kept.store.set('ready#'+OD,ATTESTED(OD));kept.store.set('instance#'+raceSpot,{pk:{S:'instance#'+raceSpot},asg:{S:vars.asg_name},firstInServiceAt:{N:String(fixed-3600000)}});await guardPromote(kept);assert.ok(kept.trace.includes('AbortOdMode'),kept.trace.slice(-6).join(','));
  for(const[m,state]of[[stray,'StopStray'],[kept,'StopPreparedOd']]){const input=sentBy(m,state),r=await run(m,input,'child-'+state);assert.equal(r.status,'PASS',state);assert.equal(m.o.odState,'stopped');assert.deepEqual(from(m,'ActionChoice'),STOP_PATH)}});
 await test('#220 a stop chosen by the supervision, past the deadline of the On-Demand host, is unchanged',async()=>{const m=runningOd('od-active',OD);m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odDeadline:{N:String(m.now-1)}});const r=await run(m,{...guardStopAt('MOCK'),action:'supervise'});stopped(r,m,'od-active',OD);assert.deepEqual(from(m,'BootstrapStop'),STOP_PATH.slice(1).filter(x=>!['ReadStopMode','StopModeChoice'].includes(x)))});

 // An operator's stop.
 for(const[state,holder]of[['spot-active',raceSpot],['degraded',raceSpot],['off',raceSpot],['degraded','']])await test('#220 an operator stop in '+state+' naming '+(holder?'the Spot that holds the address':"'none' for an address no instance holds")+': the same writes, after a second read of the address under the lease',async()=>{
  const m=runningOd(state,holder);const r=await run(m,operatorStop(holder||'none'));stopped(r,m,state,holder);assert.deepEqual(from(m,'ActionChoice'),[...STOP_PATH.slice(0,7),'ReadPlannedHolder','PlannedHolderChoice',...STOP_PATH.slice(7)])});
 for(const state of ['od-active','degraded','failback','failover-prep','spot-active'])for(const[label,expected]of[['itself',OD],['the Spot',raceSpot],["'none'",'none']])
  await test('#220 the On-Demand host holds the address in '+state+' and the input names '+label+': BadInput before the lease, nothing written',async()=>{const m=runningOd(state,OD),before=snap(m);const r=await run(m,operatorStop(expected));assert.equal(r.error,'BadInput');assert.equal(m.trace.at(-2),'ActionChoice');noWrites(m);assert.equal(snap(m),before)});
 const op=(over={},drop=[])=>{const x={...operatorStop(raceSpot),...over};for(const k of drop)delete x[k];return x};
 for(const[label,input,holder=raceSpot]of[
  ['the input before this change (no holder)',op({},['expectedHolder'])],['no holder, with a reason of origin-guard',op({reason:'guard-signal'},['expectedHolder'])],['a reason of its own',op({reason:'operator'})],
  ['an automatic stop that names a holder',{...guardStopAt('MOCK'),expectedHolder:raceSpot}],['the reason of one child with the state of the other',{...guardStopAt('MOCK'),reason:'spot-recovered'}],['an unknown reason from a child',{...guardStopAt('MOCK'),reason:'other'}],
  ['another instance',op({expectedHolder:OTHER})],['the On-Demand host while the Spot holds the address',op({expectedHolder:OD})],["'none' while the Spot holds the address",op({expectedHolder:'none'})],['an empty holder',op({expectedHolder:''})],['a holder of null',op({expectedHolder:null})],['a holder that is a list',op({expectedHolder:[raceSpot]})],
  ['the Spot while no instance holds the address',op(),''],['an empty holder while no instance holds the address',op({expectedHolder:''}),''],['a scheduler trigger',{...op(),trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()}],
  ['an event that asks for a stop',{...guardSignal(raceFixture([]),'EC2 Spot Instance Interruption Warning'),action:'stop'}]])
  await test('#220 stop input refused with no write: '+label,async()=>{const m=runningOd('degraded',holder),before=snap(m);const r=await run(m,input);assert.equal(r.error,'BadInput',m.trace.slice(-3).join(','));noWrites(m);assert.equal(snap(m),before)});
 for(const[label,holder]of[['the On-Demand host',OD],['another instance',OTHER],['no instance','']])await test('#220 the address moved to '+label+' between the check of the input and the lease: refused under the lease, the host keeps running and the lease is free',async()=>{
  const m=runningOd('degraded');withHook(m,async(s,x)=>{if(s==='Bootstrap')x.o.holder=holder});const before=snap(m);const r=await run(m,operatorStop(raceSpot));assert.equal(r.status,'FAIL');assert.ok(m.trace.includes('PlannedHolderChoice'));assert.ok(!m.trace.includes('FenceStopOd'));assert.deepEqual(outside(m),[]);assert.equal(m.store.has('lock#runtime'),false);m.o.holder=raceSpot;assert.equal(snap(m),before)});
 await test('#220 the second read of the address failing on every attempt: Failed, the host keeps running and the lease is free',async()=>{const m=runningOd('degraded',raceSpot,{failAt:'ReadPlannedHolder'}),before=snap(m);const r=await run(m,operatorStop(raceSpot));assert.equal(r.status,'FAIL');assert.deepEqual(outside(m),[]);assert.equal(snap(m),before);assert.equal(m.store.has('lock#runtime'),false)});
 await test('#220 an operator stop while another run holds the lease writes nothing',async()=>{const m=runningOd();foreignLease(m,3600000);const before=m.writes.length;leaseBusy(await run(m,operatorStop(raceSpot)),m);assert.equal(m.writes.length,before);assert.equal(m.o.odState,'running')});
 await test('#220 static: origin-guard is the only sender of a stop, its two children are the only automatic forms, and StopOd follows only the checked paths',()=>{
  const starts=[];for(const name of names)for(const[n,s]of Object.entries(readDoc(name).States))if(s.Resource?.endsWith(':startExecution')&&s.Arguments.Input.includes('"action":"stop"')){assert.ok(s.Arguments.Input.includes("'manual-' & $states.context.Execution.Id & '-"+n+"'"),n);starts.push([name,s.Arguments.Input.match(/"reason":"([^"]+)"/)[1],n])}
  assert.deepEqual(starts.sort(),[['origin-guard','guard-signal','StopStray'],['origin-guard','spot-recovered','StopPreparedOd']]);
  const c=doc.States.ActionChoice.Choices.filter(x=>x.Next==='BootstrapStop');assert.equal(c.length,1);assert.equal(c[0].Condition.split('$request.reason=').length-1,2);
  const into=Object.entries(doc.States).filter(([,s])=>[s.Next,s.Default,...(s.Choices??[]).map(x=>x.Next)].includes('FenceStopOd')).map(([n])=>n);assert.deepEqual(into.sort(),['FailbackE2eChoice','PathChoice','PlannedHolderChoice','StopModeChoice']);
  assert.equal(doc.States.PathChoice.Choices.find(x=>x.Next==='FenceStopOd').Condition,"{% $path='stop' and $request.action='supervise' %}")});

 // #222. A stop is decided on a mode read before it. While a failover or a failback uses the On-Demand host, a stop decided earlier
 // must not take it: the mode is read again under the lease.
 const kept=(m,before)=>{assert.deepEqual(outside(m),[]);assert.equal(snap(m),before);assert.equal(m.store.has('lock#runtime'),false)};
 const REFUSED=[...STOP_PATH.slice(0,7),'Release','EndChoice','Done'];
 for(const reason of ['guard-signal','spot-recovered'])for(const state of ['failover-prep','od-active','failback'])for(const[label,holder]of[['the Spot',raceSpot],['the On-Demand host',OD],['no instance','']])
  await test('#222 the automatic stop '+reason+' in '+state+' with '+label+' holding the address: a normal end, the host keeps running',async()=>{const m=runningOd(state,holder),before=snap(m);const r=await run(m,guardStopAt('MOCK',reason));assert.equal(r.status,'PASS');assert.deepEqual(from(m,'ActionChoice'),REFUSED);kept(m,before)});
 for(const state of ['failover-prep','od-active','failback'])for(const holder of [raceSpot,''])
  await test('#222 an operator stop in '+state+' naming '+(holder?'the Spot':"'none'")+': FAILED for the operator to see, the host keeps running and the mode does not move',async()=>{const m=runningOd(state,holder),before=snap(m);const r=await run(m,operatorStop(holder||'none'));assert.equal(r.status,'FAIL');assert.ok(!m.trace.includes('ReadPlannedHolder'));kept(m,before)});
 for(const input of [guardStopAt('MOCK'),operatorStop(raceSpot)]){const who=input.reason?'automatic':'operator';
  await test('#222 the mode read under the lease decides, not the first one: '+who+' stop',async()=>{
   const started=runningOd('spot-active');withHook(started,async(s,x)=>{if(s==='Bootstrap')x.store.get('mode').state.S='failover-prep'});await run(started,input);assert.deepEqual(outside(started),[]);assert.equal(started.o.odState,'running');assert.equal(mode(started),'failover-prep');assert.equal(started.store.has('lock#runtime'),false);
   const over=runningOd('failback');withHook(over,async(s,x)=>{if(s==='Bootstrap')x.store.get('mode').state.S='spot-active'});stopped(await run(over,input),over,'spot-active',raceSpot)});
  await test('#222 the second read of the mode failing on every attempt: Failed, the host keeps running and the mode does not move: '+who+' stop',async()=>{const m=runningOd('spot-active',raceSpot,{failAt:'ReadStopMode'}),before=snap(m);const r=await run(m,input);assert.equal(r.status,'FAIL');kept(m,before)})}
 // The race of the Issue: origin-guard reads spot-active, its next read takes seconds, and the prepare starts the host in between.
 for(const[label,prepare]of[['a Spot interruption',m=>guardSignal(m,'EC2 Spot Instance Interruption Warning')],['two failed refreshes',()=>duplicatePrepares['health-failed-twice']()]])
  await test('#222 race: an origin-guard that read the mode before '+label+' moved it asks for the stop of the host the failover started; the failover completes',async()=>{
   let stale;const m=raceFixture([readyResult()],{
    PollBoot:async x=>{const md=x.store.get('mode');assert.deepEqual([md.state.S,x.o.odState],['failover-prep','running']);
     md.state.S='spot-active';const at=x.trace.length;withHook(x,async s=>{if(s==='Begin')x.store.get('mode').state.S='failover-prep'});
     assert.equal((await guardRun(x,reconcile(x,'manual-stale'),'stale')).status,'PASS');const sent=x.writes.filter(w=>w.state==='StopStray');assert.equal(sent.length,1,x.trace.slice(at).join(','));
     stale=await replay(doc,x,JSON.parse(sent[0].args.Input),1500,'stale-stop');assert.equal(x.trace.at(-4),'StopModeChoice')},
    ReadOdPromotion:async x=>{x.o.spotState='shutting-down';assert.equal((await guardPromote(x)).status,'PASS')}});
   const r=await replay(doc,m,prepare(m),4000,'prepare');assert.ok(!m.hookError,String(m.hookError));assert.equal(stale.status,'PASS');assert.equal(r.status,'PASS',m.trace.slice(-6).join(','));
   assert.deepEqual([mode(m),m.o.holder,m.o.odState,m.store.has('lock#runtime')],['od-active',OD,'running',false]);assert.ok(!m.writes.some(x=>x.operation==='stopInstances'))});
}
// #206. A prepare whose promote-od child is refused by the promotion limit (two in 30 minutes) stays in failover-prep with the address
// on the failing Spot. No definition completes it. These replays fix the operator's procedure of the README (README.md of this root,
// "Operator recovery of a failover stopped by the promotion limit") on the real definitions: nothing here is a change of them.
export const stuckFailover=(extra={})=>{const m=raceFixture([readyResult()],{},{holder:raceSpot,commandFailAt:['RefreshSpotSmoke'],promotion:{pk:{S:'promotion'},holder:{S:raceSpot},target:{S:raceSpot},at:{N:String(fixed-300000)},day:{S:'2026-10-21'},dayMoves:{N:'2'},times:{L:[{N:String(fixed-900000)},{N:String(fixed-300000)}]},ttl:{N:'1'}},...extra});
 m.store.set('instance#'+raceSpot,{pk:{S:'instance#'+raceSpot},asg:{S:vars.asg_name},firstInServiceAt:{N:String(fixed-3600000)},healthFailures:{N:'2'}});m.store.get('ready#'+raceSpot).validUntil={N:String(fixed+60000)};m.children=[];
 // Each prepare that asks for its promotion gets a real promote-od child of its own.
 return withHook(m,async(s,x)=>{if(s!=='ReadOdPromotion'||x.attempt||x.promoted===x.label)return;x.promoted=x.label;const from=x.trace.length;const r=await guardRun(x,{trigger:'manual',scheduledTime:'manual-child-'+x.label,intent:'promote-od'},'child-'+x.label);x.children.push({status:r.status,trace:x.trace.slice(from)})})};
async function stuckFailoverTests(test){
 const minute=n=>fixed+n*60000,day=m=>m.store.get('day#2026-10-21'),mode=m=>m.store.get('mode').state.S;
 const standby=async(m,at,label,input)=>{m.now=minute(at);m.label=label;const from=m.trace.length,w=m.writes.length;const r=await replay(readDoc('od-standby'),m,input,4000,label);return {r,trace:m.trace.slice(from),writes:m.writes.slice(w)}};
 const tick=async(m,at)=>{m.now=minute(at);const from=m.trace.length,w=m.writes.length;const r=await guardRun(m,{trigger:'scheduler',scheduledTime:new Date(m.now).toISOString()},'tick-'+at);return {r,trace:m.trace.slice(from),writes:m.writes.slice(w)}};
 const stop=(m,at,key='stop',holder=raceSpot)=>standby(m,at,key,operatorStop(holder,'manual-operator-'+key));
 const prepare=(m,at,key='prepare',holder=raceSpot)=>standby(m,at,key,operatorPrepare(holder,'manual-operator-'+key));
 // 18:00 the health prepare is refused at the limit; 19:30 the first tick past the 80 minutes marks it degraded.
 const refusedPrepare=async()=>{const m=stuckFailover();const x=await standby(m,0,'health',duplicatePrepares['health-failed-twice']());assert.equal(x.r.status,'FAIL');assert.equal(m.children[0].status,'FAIL');assert.equal(m.children[0].trace.at(-2),'PromotionPolicy');
  assert.deepEqual([mode(m),m.o.holder,m.o.odState,day(m).starts.N],['failover-prep',raceSpot,'running','1']);return m};
 const degraded=async()=>{const m=await refusedPrepare();const x=await tick(m,90);assert.equal(x.r.status,'PASS');assert.ok(x.trace.includes('OrphanDegraded'));assert.deepEqual([mode(m),m.o.holder,m.o.odState],['degraded',raceSpot,'running']);return m};
 const recovered=(x,m,starts='2')=>{assert.equal(x.r.status,'PASS',x.trace.slice(-5).join(','));assert.deepEqual([mode(m),m.o.holder,m.o.odState,day(m).starts.N,m.store.get('promotion').dayMoves.N,m.store.has('lock#runtime')],['od-active',OD,'running',starts,'3',false]);assert.ok(x.trace.includes('PlannedFailoverMode'))};
 const nothing=(x,last)=>{assert.equal(x.r.status,'FAIL');assert.equal(x.trace.at(-2),last,x.trace.slice(-4).join(','));assert.deepEqual(x.writes,[])};

 await test('#206 the stuck state: until 80 minutes the ticks and a prepare change nothing, then the tick marks it degraded; the address stays on the failing Spot',async()=>{
  const m=await refusedPrepare();for(const at of [30,60]){const x=await tick(m,at);assert.equal(x.trace.at(-1),'PrepareOwnsFailover');assert.deepEqual(x.writes,[])}
  const early=await prepare(m,70);assert.equal(early.r.status,'PASS');assert.equal(early.trace.at(-1),'PrepareOwnedByPeer');assert.deepEqual(early.writes,[]);assert.equal(day(m).starts.N,'1');
  assert.ok((await tick(m,90)).trace.includes('OrphanDegraded'));assert.equal(mode(m),'degraded');assert.equal(m.o.holder,raceSpot)});
 await test('#206 procedure: degraded, stop, then the operator prepare on the Spot holder: the On-Demand host takes the address with one more start and one more move',async()=>{
  const m=await degraded();const s=await stop(m,95);assert.equal(s.r.status,'PASS');assert.deepEqual([mode(m),m.o.holder,m.o.odState,m.o.odPublic,m.store.has('lock#runtime')],['degraded',raceSpot,'stopped',false,false]);recovered(await prepare(m,96),m);assert.equal(m.children[1].status,'PASS')});
 await test('#206 without waiting for the tick: an operator reconcile of origin-guard just past the 80 minutes marks it degraded too, one just before does not',async()=>{
  const m=await refusedPrepare();const run=async(at,key)=>{m.now=minute(at);const w=m.writes.length;const r=await guardRun(m,reconcile(m,'manual-'+key),key);assert.equal(r.status,'PASS');return m.writes.length-w};
  assert.equal(await run(79,'early'),0);assert.equal(mode(m),'failover-prep');await run(81,'late');assert.deepEqual([mode(m),m.o.holder,m.o.odState],['degraded',raceSpot,'running']);await stop(m,83);recovered(await prepare(m,84),m)});
 await test('#206 the prepare takes exactly the four fields of the README: without the holder, or with a reason, it is BadInput before the lease with no write',async()=>{
  const m=await degraded();await stop(m,95);const input=operatorPrepare(raceSpot,'manual-operator-x'),{expectedHolder,...old}=input;
  for(const bad of [old,{...input,reason:'operator'}]){const x=await standby(m,96,'bad',bad);nothing(x,x.trace.at(-2));assert.equal(x.r.error,'BadInput')}recovered(await prepare(m,97),m)});
 await test('#206 the order matters: a prepare without the stop is refused with no write (the On-Demand host runs)',async()=>{const m=await degraded();nothing(await prepare(m,93),'PrepareGate');assert.equal(day(m).starts.N,'1')});
 await test('#206 past 80 minutes but before a tick the mode is still failover-prep: a prepare is refused with no write, and a stop is refused too (#222)',async()=>{const m=await refusedPrepare();nothing(await prepare(m,85,'a'),'PrepareGate');assert.equal((await stop(m,86,'early')).r.status,'FAIL');assert.deepEqual([mode(m),m.o.odState],['failover-prep','running']);
  assert.ok((await tick(m,90)).trace.includes('OrphanDegraded'));assert.equal((await stop(m,91)).r.status,'PASS');recovered(await prepare(m,92,'c'),m)});
 await test('#206 a stop before the 80 minutes is refused (#222): the host keeps running, and the procedure works once the tick marks it degraded',async()=>{
  const m=await refusedPrepare();const x=await stop(m,20,'early');assert.equal(x.r.status,'FAIL');assert.deepEqual([mode(m),m.o.holder,m.o.odState,m.store.has('lock#runtime')],['failover-prep',raceSpot,'running',false]);assert.equal((await prepare(m,21,'a')).trace.at(-1),'PrepareOwnedByPeer');assert.ok((await tick(m,90)).trace.includes('OrphanDegraded'));assert.equal((await stop(m,91)).r.status,'PASS');recovered(await prepare(m,92,'b'),m)});
 await test('#206 a tick between the stop and the prepare fails with an alert, writes nothing and does not block the prepare',async()=>{const m=await degraded();await stop(m,115);const x=await tick(m,120);nothing(x,'PromotionPolicy');recovered(await prepare(m,121),m)});

 // What the operator checks first. Each unmet condition, and what it costs.
 await test('#206 check the limit first: with two promotions still in the last 30 minutes the prepare spends a start and is stuck again',async()=>{const m=await degraded();await stop(m,95);m.store.get('promotion').times={L:[{N:String(minute(80))},{N:String(minute(85))}]};const x=await prepare(m,96);assert.equal(x.r.status,'FAIL');assert.deepEqual([mode(m),m.o.holder,day(m).starts.N],['failover-prep',raceSpot,'2'])});
 for(const[label,edit,last]of[
  ['the three starts of the day are spent',m=>{day(m).starts.N='3'},'PrepareGate'],['standby-hold is set',m=>{m.store.set('standby-hold',{pk:{S:'standby-hold'}})},'PrepareGate'],['the database is not available',m=>{m.o.dbStatus='upgrading'},'PrepareGate'],['no instance holds the address any more while the input names the Spot',m=>{m.o.holder=''},'ActionChoice'],['an instance outside the group holds the address',m=>{m.o.holder='i-0000000000000000f'},'SnapshotGate']])
  await test('#206 refused with no write when '+label,async()=>{const m=await degraded();await stop(m,95);edit(m);nothing(await prepare(m,180),last);assert.equal(mode(m),'degraded')});
 await test('#206 refused with no write after 21:40',async()=>{const m=await degraded();await stop(m,95);nothing(await prepare(m,221),'PrepareGate')});
 await test('#206 a Spot healthy again (its ready# valid) needs no failover: the prepare is refused with no start, and the next tick returns to spot-active',async()=>{
  const m=await degraded();await stop(m,95);m.store.get('ready#'+raceSpot).validUntil={N:String(minute(110))};const x=await prepare(m,96);assert.equal(x.r.status,'FAIL');assert.deepEqual([mode(m),day(m).starts.N,m.o.odState],['degraded','1','stopped']);await tick(m,100);assert.deepEqual([mode(m),m.o.holder],['spot-active',raceSpot])});
 await test('#206 the stop names the holder too (#220): with the On-Demand host holding the address, neither the Spot nor the host as the holder stops it, and nothing is written',async()=>{const m=await degraded();m.o.holder=OD;for(const[key,holder]of[['a',raceSpot],['b',OD],['c','none']]){const x=await stop(m,95,key,holder);nothing(x,'ActionChoice');assert.equal(x.r.error,'BadInput')}assert.deepEqual([m.o.holder,m.o.odState,mode(m)],[OD,'running','degraded'])});
 await test('#206 with no holder left the procedure is not needed: the tick after degraded asks to adopt the running On-Demand host',async()=>{const m=await degraded();Object.assign(m.o,{holder:'',spots:[],desired:0});const x=await tick(m,95);assert.equal(x.r.status,'PASS');assert.deepEqual(x.writes.filter(w=>w.operation==='startExecution').map(w=>JSON.parse(w.args.Input).reason),['unheld-od-adopt'])});
 await test('#206 left alone, day-close ends the day off',async()=>{const m=closing(await degraded(),async(s,x)=>{if(s==='ReadPark')x.o.holder=OD});m.now=Date.parse('2026-10-21T13:00:00.000Z');const r=await runClose(m,'close');assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));assert.deepEqual([mode(m),m.o.holder,m.o.odState],['off',OD,'stopped'])});
}
// origin-guard on the notice inside another run: conflicts apply to this run only.
const noticeRunAt=async(m,conflicts)=>{const saved=m.o.conflicts;m.o.conflicts={...conflicts};const r=await noticeRun(m);m.o.conflicts=saved;return r};
// Not awaited here: api-release.test.mjs imports this module, and would wait for it while it waits for that import.
// The exit code is 1 until every test has passed, so a run that stops halfway is not a pass.
if(process.argv[1]===fileURLToPath(import.meta.url)){process.exitCode=1;main().then(()=>{process.exitCode=0})}
