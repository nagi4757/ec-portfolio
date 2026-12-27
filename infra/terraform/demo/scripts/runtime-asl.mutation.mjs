#!/usr/bin/env node
// Offline mutations execute real generated JSONata and the strict fixture's atomic DynamoDB condition interpreter.
import assert from 'node:assert/strict';
import {doomedHolder,launchDocs,noon1210,failuresOnly,churn,graceFixture,superviseNow,launchRun,odActiveAt,jst,LAUNCH_DAY,scaledIn,resumedSpot,racing,racingTick,raceWhile,unobserved,mailRun,mailed,cooledDown,NO_CAPACITY} from './runtime-asl.test.mjs';
import {unheldSpotSpentStarts} from './runtime-asl.test.mjs';
import {guardPrepareAt,guardStopAt,operatorStop,runningOd,operatorPrepare,plannedSpot,protectedState,refreshRace} from './runtime-asl.test.mjs';
import {spotAttestations,attestRun,failOnce,lateDay,spentDay,duplicatePrepares} from './runtime-asl.test.mjs';
import {morning,checkEnds,openRun} from './runtime-asl.test.mjs';
import {endedSpot,hookRun,guardSignal as signalOf,preparesSent as preparesOf} from './runtime-asl.test.mjs';
import {bootingOd,odRunningEvent,proofRequested,failbackChild,failbackInput,odStopRequested,failbackParent,failbackParentInput,readDoc,fixture,transform,evaluate,contract,vars,replay,caughtResponseLossFixture,notReady,readyResult,hostFailure,prepareFixture,prepareInput,sent,afterFirstRead,raceSpot,raceFixture,guardSignal,guardPromote,foreignLease,QUIESCE,orphanFixture,reconcile,awsWrites,crossedClose,failingRun,racingPrepares,closeFixture,closeInput,runClose,closing,lostResponse,handoff,odHeldClose,closeHandoff,handoffDecisions,LEASE_HANDOFF,RDS_START_PENDING,rdsStart,rdsPolls,recoveredPromotion,spotRecovered,readers,readerRun,guardNotice,preparesSent,peerFixture,guardPrepare,lateDuplicate,preparing,withHook,interruptedSpot,odStateEvent,guardHealth,failingRefresh,promoteOdChild,promoteOdInput,staleEniError,accessDeniedError,ec2Cause,SPOT_ENI,unheldOd,unheldOdAt,adoptRun,adoptRequested,failbackReady,supersededRefresh,cancelCause} from './runtime-asl.test.mjs';
const fixed=Date.parse('2026-10-21T09:00:00.000Z'),SPOT='i-00000000000000002';
const owner='arn:aws:states:ap-northeast-1:111111111111:execution:MOCK:test',token='MOCK-token',until=fixed+8880000;
const names=['day-open','ready-check','day-close','origin-guard','od-standby','api-release'];
let killed=0,controls=0;const byType={};
function scrub(tx){for(const item of tx){const v=Object.values(item)[0],expr=(v.ConditionExpression??'')+' '+(v.UpdateExpression??'');for(const k of Object.keys(v.ExpressionAttributeNames??{}))if(!new RegExp(k+'(?![A-Za-z0-9_])').test(expr))delete v.ExpressionAttributeNames[k];for(const k of Object.keys(v.ExpressionAttributeValues??{}))if(!new RegExp(k+'(?![A-Za-z0-9_])').test(expr))delete v.ExpressionAttributeValues[k];}}
async function prepared(st){
 const m=fixture();const md=m.store.get('mode');const modeOp=st.Arguments.TransactItems.map(x=>x.ConditionCheck??x.Update).find(x=>x?.Key?.pk?.S==='mode');md.state.S=modeOp.ExpressionAttributeValues[':spotIntent']?'spot-active':modeOp.ExpressionAttributeValues[':s0'].S;
 const mode=structuredClone(md),ctx={Execution:{Id:owner,StartTime:new Date(fixed).toISOString()},State:{EnteredTime:new Date(fixed).toISOString()}};
 const b={mode,request:{trigger:'manual',scheduledTime:'manual-MUTATION',intent:'promote-spot'},token,writeUntil:until,startedAt:fixed,target:SPOT,holder:vars.od_instance_id,liveSha:vars.expected_image_sha,tdArn:'arn:aws:ecs:ap-northeast-1:111111111111:task-definition/ec-portfolio-demo-api:42',promotion:{},launchDay:{},day:{odStartedAt:{N:'1000'}},orphanDay:{odStartedAt:{N:'1000'}},dayKey:'day#2026-10-21',group:{Instances:[{InstanceId:SPOT,LifecycleState:'InService',HealthStatus:'Healthy'}]},event:{},signalTarget:SPOT,signalField:'interruptionAt',states:{context:ctx}};
 m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odStartedAt:{N:'1000'},odDeadline:{N:String(fixed+7200000)}});
 // AdoptMode binds the proof of this start (ready#OD) and the day's deadline margin.
 m.store.set('ready#'+vars.od_instance_id,{pk:{S:'ready#'+vars.od_instance_id},instanceId:{S:vars.od_instance_id},sha:{S:vars.expected_image_sha},taskDefinition:{S:b.tdArn},readyAt:{N:'2000'},validUntil:{N:String(fixed+600000)}});
 m.store.set('lock#runtime',{pk:{S:'lock#runtime'},owner:{S:owner},lockToken:{S:token},expiresAt:{N:String(fixed+9600000)},writeUntil:{N:String(until)},redriveCount:{N:'0'}});
 m.store.set('ready#'+SPOT,{pk:{S:'ready#'+SPOT},instanceId:{S:SPOT},sha:{S:vars.expected_image_sha},taskDefinition:{S:b.tdArn},validUntil:{N:String(fixed+600000)}});
 if(JSON.stringify(st.Arguments).includes('$request.expectedHolder')){b.request={...operatorPrepare(SPOT)};m.store.get('ready#'+SPOT).validUntil.N=String(fixed-61000)}
 return {m,b,args:await transform(st.Arguments,b,fixed)};
}
async function rejected(m,args,label){const before=m.writes.length;await assert.rejects(()=>m.call('arn:aws:states:::aws-sdk:dynamodb:transactWriteItems',args,label),e=>e.awsError==='DynamoDb.TransactionCanceledException');assert.equal(m.writes.length,before);}
async function mutation(st,type,edit,corrupt){
 const c=await prepared(st);await c.m.call(st.Resource,c.args,'unmutated-control');assert.ok(c.m.writes.length>0);controls++;
 const bad=await prepared(st);await corrupt(bad);await rejected(bad.m,bad.args,'unmutated-denial');controls++;
 const mut=structuredClone(bad.args);edit(mut.TransactItems);scrub(mut.TransactItems);
 const before=bad.m.writes.length;await bad.m.call(st.Resource,mut,'mutated');assert.ok(bad.m.writes.length>before,'Mutant must violate denied-write invariant');killed++;byType[type]=(byType[type]??0)+1;
}
const lockOp=tx=>tx.map(x=>x.Update??x.Delete).find(x=>x?.Key?.pk?.S==='lock#runtime');
const modeOp=tx=>tx.map(x=>x.ConditionCheck??x.Update).find(x=>x?.Key?.pk?.S==='mode');
function removePart(op,part){assert.ok(op.ConditionExpression.includes(part),part);op.ConditionExpression=op.ConditionExpression.replace(part+' AND ','').replace(' AND '+part,'');assert.ok(!op.ConditionExpression.includes(part));}
for(const name of names){const doc=readDoc(name);contract(doc,name);
 for(const[n,st]of Object.entries(doc.States)){
  if(st.Type!=='Task'||!st.Resource.endsWith(':transactWriteItems'))continue;
  if(!st.Arguments.TransactItems.some(x=>x.Update?.Key.pk.S==='lock#runtime'||x.Delete?.Key.pk.S==='lock#runtime'))continue;
  await mutation(st,'owner',tx=>removePart(lockOp(tx),'#owner = :owner'),async({m})=>{m.store.get('lock#runtime').owner.S='FOREIGN'});
  await mutation(st,'token',tx=>removePart(lockOp(tx),'lockToken = :token'),async({m})=>{m.store.get('lock#runtime').lockToken.S='FOREIGN'});
  await mutation(st,'lease-expiry',tx=>removePart(lockOp(tx),'expiresAt > :minExpiry'),async({m})=>{m.store.get('lock#runtime').expiresAt.N=String(fixed-1)});
  await mutation(st,'enabled',tx=>removePart(modeOp(tx),'enabled = :yes'),async({m})=>{m.store.get('mode').enabled.BOOL=false});
  await mutation(st,'approval-binding',tx=>removePart(modeOp(tx),'approvalRef = :approval'),async({m})=>{m.store.get('mode').approvalRef.S='DIFFERENT-APPROVAL'});
  await mutation(st,'maintenance',tx=>tx.splice(tx.findIndex(x=>x.ConditionCheck?.Key.pk.S==='maintenance'),1),async({m})=>{m.store.set('maintenance',{pk:{S:'maintenance'}})});
  await mutation(st,'current-redrive',tx=>{removePart(lockOp(tx),':currentRedrive = :zero');removePart(modeOp(tx),':currentRedrive = :zero')},async({b,args})=>{b.states.context.Execution.RedriveCount=1;const next=await transform(st.Arguments,b,fixed);Object.assign(args,next)});
  await mutation(st,'stored-redrive',tx=>removePart(lockOp(tx),'redriveCount = :zero'),async({m})=>{m.store.get('lock#runtime').redriveCount.N='1'});
 }
 // Full graph mutation must be rejected rather than silently compiled away.
 const bad=structuredClone(doc);bad.States.ReadMaintenance.Next='Init';assert.throws(()=>contract(bad,name),e=>e.code==='ERR_ASSERTION');killed++;byType['ArmGate-dominance']=(byType['ArmGate-dominance']??0)+1;
 // Each initial arming condition mutant is evaluated against a real bad context.
 const arm=doc.States.ArmGate.Choices[0].Condition;
 const cases=[['enabled',"$mode.enabled.BOOL = true",()=>{const md=fixture().store.get('mode');md.enabled.BOOL=false;return {mode:md,maintenance:false,request:{trigger:'manual'}}}],['maintenance','$maintenance = false',()=>({mode:fixture().store.get('mode'),maintenance:true,request:{trigger:'manual'}})],['approval',"$length($trim($mode.approvalRef.S)) > 0",()=>{const md=fixture().store.get('mode');md.approvalRef.S=' ';return {mode:md,maintenance:false,request:{trigger:'manual'}}}],['expiry',"$toMillis($mode.armedUntil.S) > $millis()",()=>{const md=fixture().store.get('mode');md.armedUntil.S=new Date(fixed-1).toISOString();return {mode:md,maintenance:false,request:{trigger:'manual'}}}],['4h-max',"$toMillis($mode.armedUntil.S) - $millis() <= 14400000",()=>{const md=fixture().store.get('mode');md.armedUntil.S=new Date(fixed+14400001).toISOString();return {mode:md,maintenance:false,request:{trigger:'manual'}}}],['rehearsal-manual',"$request.trigger = 'manual'",()=>({mode:fixture().store.get('mode'),maintenance:false,request:{trigger:'scheduler'}})]];
 for(const[label,part,context]of cases){const bindings=context();assert.equal(await evaluate(arm,bindings,fixed),false);assert.ok(arm.includes(part),part);assert.equal(await evaluate(arm.replace(part,'true'),bindings,fixed),true);killed++;byType['ArmGate-'+label]=(byType['ArmGate-'+label]??0)+1;controls++;}
 // Redrive starts at an external failed Task. Weakening its argument guard must be detected by a bad current context.
 for(const[n,st]of Object.entries(doc.States))if(st.Type==='Task'&&st.Resource.includes('aws-sdk:')&&!/:(get|describe|list|transactWriteItems)/i.test(st.Resource)){
  const first=typeof st.Arguments==='string'?st.Arguments:Object.values(st.Arguments)[0];const b={writeUntil:until,target:SPOT,liveSha:vars.expected_image_sha,states:{context:{Execution:{RedriveCount:1}}}};await assert.rejects(()=>evaluate(first,b,fixed),e=>e.code==='D3141');const mutant=first.replace(/\$assert\([\s\S]+?,'Redriven or expired write Task'\); /,'');assert.notEqual(first,mutant);await evaluate(mutant,b,fixed);killed++;byType['direct-redrive']=(byType['direct-redrive']??0)+1;controls++;
 }
}

// Behavioral mutations of reviewed cross-state recovery and concurrency contracts.
const md=(state='spot-active')=>{const m=fixture().store.get('mode');m.state.S=state;return m};
const req=(extra={})=>({trigger:'manual',scheduledTime:'manual-behavior',...extra});
const td='arn:aws:ecs:ap-northeast-1:111111111111:task-definition/ec-portfolio-demo-api:42';
const ready=(id)=>({pk:{S:'ready#'+id},instanceId:{S:id},sha:{S:vars.expected_image_sha},taskDefinition:{S:td},validUntil:{N:String(fixed+600000)}});
async function behavioral(label,name,factory,input,edit,safety){
 const control=factory(),a=await replay(readDoc(name),control,input,1500);await safety(a,control,false);controls++;
 const mutant=readDoc(name);edit(mutant);const m=factory(),b=await replay(mutant,m,input,1500);await safety(b,m,true);killed++;byType['behavioral-'+label]=1;
}
await behavioral('close-duplicate','day-close',()=>{const m=fixture({mode:md('off')});m.store.set('run#day-close#manual-behavior',{pk:{S:'run#day-close#manual-behavior'}});return m},req({rdsStop:'self',parkEip:'od'}),doc=>{const tx=doc.States.CloseMode.Arguments.TransactItems;tx.splice(tx.findIndex(x=>x.ConditionCheck?.Key.pk.S.includes('run#day-close')),1)},async(r,m,mut)=>{assert.equal(m.store.get('mode').state.S,mut?'degraded':'off');assert.equal(m.writes.length>0,mut)});
await behavioral('failure-hotloop','od-standby',()=>fixture({mode:md(),holder:'',failAt:'SetDesiredSha',midHook:async(st,m)=>{if(st==='MarkDegraded')m.store.get('mode').enabled.BOOL=false}}),operatorPrepare('none'),doc=>{doc.States.MarkDegraded.Catch[0].Next='Failure'},async(r,m,mut)=>assert.equal(r.status,mut?'LIMIT':'FAIL'));
await behavioral('cooldown-reip','od-standby',()=>fixture({mode:md('od-active'),odState:'running',holder:vars.od_instance_id,desired:1,spots:[SPOT],spotNoPublic:true,spotLaunchAt:fixed-3600000,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},launchWindowStart:{N:String(fixed-1000)},launchCount:{N:'3'},abandonCount:{N:'0'},launchFailures:{N:'3'}}}),req({action:'supervise'}),doc=>{doc.States.CooldownReIpGate.Choices[0].Condition='{% true %}'},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='setDesiredCapacity'),mut));
await behavioral('ready-ttl','ready-check',()=>{const stamp=ready(SPOT);stamp.validUntil.N=String(fixed-1);return fixture({mode:md(),spots:[SPOT],desired:1,holder:SPOT,ready:{[SPOT]:stamp}})},req(),doc=>{const st=doc.States.ReadyChoice.Choices[0];st.Condition=st.Condition.replace('$number($ready.validUntil.N)>$millis()','true')},async(r,m,mut)=>assert.equal(r.status,mut?'PASS':'FAIL'));
await behavioral('holder-event-only','od-standby',()=>{const m=md();m.scope.S='production';delete m.armedUntil;return fixture({mode:m,desired:1,spots:[SPOT],holder:SPOT})},{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-event-0001',source:'aws.ec2','detail-type':'EC2 Spot Instance Interruption Warning',detail:{'instance-id':'i-99999999999999999'}}},doc=>{doc.States.PrepareGate.Choices[0].Condition='{% true %}'},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='startInstances'),mut));
await behavioral('first-inservice-settle','od-standby',()=>fixture({mode:md('od-active'),odState:'running',odPublic:true,holder:vars.od_instance_id,spots:[SPOT],desired:1,day:{pk:{S:'day#2026-10-21'},odDeadline:{N:String(fixed+7200000)},odStartedAt:{N:String(fixed-3600001)},starts:{N:'1'},failbacks:{N:'0'}},instanceRecord:{pk:{S:'instance#'+SPOT},firstInServiceAt:{N:String(fixed-1000)}}}),req({action:'supervise'}),doc=>{const st=doc.States.FailbackIdentity.Choices[0];st.Condition=st.Condition.replace('$millis()-$number($failbackRecord.firstInServiceAt.N)>=900000','true')},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).intent==='failback'),mut));
await behavioral('final-doom-fence','origin-guard',()=>fixture({mode:md(),desired:1,spots:[SPOT],ready:{[SPOT]:ready(SPOT)},midHook:async(st,m)=>{if(st==='FenceAssociate')m.store.set('instance#'+SPOT,{pk:{S:'instance#'+SPOT},interruptionAt:{N:String(m.now)}})}}),req({intent:'promote-spot',target:SPOT}),doc=>{const tx=doc.States.FenceAssociate.Arguments.TransactItems;tx.splice(tx.findIndex(x=>x.ConditionCheck?.Key.pk.S.includes('instance#')),1)},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='associateAddress'),mut));
await behavioral('approval-reset-no-write','origin-guard',()=>fixture({mode:md(),desired:1,spots:[SPOT],ready:{[SPOT]:ready(SPOT)},midHook:async(st,m)=>{if(st==='FenceAssociate')m.store.get('mode').approvalRef.S='NEW-APPROVAL'}}),req({intent:'promote-spot',target:SPOT}),doc=>{for(const st of Object.values(doc.States))if(st.Resource?.endsWith(':transactWriteItems')){const mo=modeOp(st.Arguments.TransactItems);if(mo)removePart(mo,'approvalRef = :approval');scrub(st.Arguments.TransactItems)}},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='associateAddress'),mut));

// Reproduce the independently reviewed caught-response-loss -> degraded -> expired-ready boundary on the same store.
{
 const a=await caughtResponseLossFixture(),n=a.writes.length;const r=await replay(readDoc('origin-guard'),a,req({intent:'reconcile',scheduledTime:'manual-lost-response-second'}));assert.equal(r.status,'PASS');assert.ok(a.writes.slice(n).some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='observed-holder-proof-expired'));controls++;
 const doc=readDoc('origin-guard'),c=doc.States.Reconcile.Choices.find(x=>x.Next==='RecoverNeedsProof');assert.ok(c.Condition.includes("['failover-prep','failback','degraded']"));c.Condition=c.Condition.replace("['failover-prep','failback','degraded']","['failover-prep','failback']");const b=await caughtResponseLossFixture(),before=b.writes.length;const result=await replay(doc,b,req({intent:'reconcile',scheduledTime:'manual-lost-response-second'}));assert.equal(result.status,'FAIL');assert.ok(!b.writes.slice(before).some(x=>x.operation==='startExecution'&&JSON.parse(x.args.Input).reason==='observed-holder-proof-expired'));killed++;byType['behavioral-caught-loss-degraded']=1;
}
{
 const a=await caughtResponseLossFixture(),n=a.calls.length;await replay(readDoc('od-standby'),a,req({action:'supervise',reason:'observed-holder-proof-expired'}));assert.ok(a.calls.slice(n).some(x=>x.state==='SuperviseOdReadiness'&&x.args.Parameters.checkMode[0]==='endToEnd'));controls++;
 const doc=readDoc('od-standby');doc.States.SuperviseOdReadiness.Arguments.Parameters.checkMode=['local'];const b=await caughtResponseLossFixture(),before=b.calls.length;await replay(doc,b,req({action:'supervise',reason:'observed-holder-proof-expired'}));assert.ok(!b.calls.slice(before).some(x=>x.state==='SuperviseOdReadiness'&&x.args.Parameters.checkMode[0]==='endToEnd'));killed++;byType['behavioral-caught-loss-e2e-proof']=1;
}
// The On-Demand boot race: each safety condition of the bounded recheck, removed alone, must change a real replay.
{
 const OD=vars.od_instance_id,recheck=doc=>doc.States.OdReadinessChoice.Choices.find(c=>c.Next==='OdReadinessRecheck');
 const drop=(doc,part)=>{const c=recheck(doc);assert.ok(c.Condition.includes(part),part);c.Condition=c.Condition.replace(part,'')};
 const STATUS="$commandStatus='Failed' and ",CODE="$commandCode=75 and ",OUTPUT="$commandOutput in ['NOT_READY convergence-in-progress','NOT_READY convergence-start-queued'] and ",COUNT="$odReadinessRechecks<24 and ",WALL=" and $millis()<$odBootAt+1200000";
 const once=(r,m,mut)=>assert.equal(sent(m)>1,mut,'re-send '+sent(m));
 await behavioral('recheck-any-failure','od-standby',()=>prepareFixture([hostFailure()]),prepareInput(),d=>{drop(d,STATUS);drop(d,CODE);drop(d,OUTPUT)},once);
 await behavioral('recheck-status','od-standby',()=>prepareFixture([{...notReady(),Status:'TimedOut'},readyResult()]),prepareInput(),d=>drop(d,STATUS),once);
 await behavioral('recheck-exit-code','od-standby',()=>prepareFixture([hostFailure(1,'NOT_READY convergence-in-progress'),readyResult()]),prepareInput(),d=>drop(d,CODE),once);
 await behavioral('recheck-output','od-standby',()=>prepareFixture([hostFailure(75,'other'),readyResult()]),prepareInput(),d=>drop(d,OUTPUT),once);
 await behavioral('recheck-count-limit','od-standby',()=>prepareFixture([notReady()]),prepareInput(),d=>drop(d,COUNT),async(r,m,mut)=>assert.equal(sent(m)>25,mut));
 await behavioral('recheck-counter-frozen','od-standby',()=>prepareFixture([notReady()]),prepareInput(),d=>{d.States.OdReadinessRecheck.Assign.odReadinessRechecks=0},async(r,m,mut)=>assert.equal(sent(m)>25,mut));
 const atDeadline=(offset)=>{let boot,reads=0;return async(state,m)=>{if(state==='StartOd')boot=m.now;if(state==='OdReadinessRead'&&++reads===1)m.now=boot+1200000+offset}};
 await behavioral('recheck-absolute-deadline','od-standby',()=>prepareFixture([notReady(),readyResult()],{midHook:atDeadline(1)}),prepareInput(),d=>{const c=recheck(d);assert.ok(c.Condition.endsWith(WALL+' %}'));c.Condition=c.Condition.replace(WALL,'')},async(r,m,mut)=>assert.equal(m.trace.includes('OdReadinessRecheck'),mut));
 await behavioral('recheck-gate-deadline','od-standby',()=>prepareFixture([notReady(),readyResult()],{midHook:atDeadline(-5000)}),prepareInput(),d=>{d.States.OdReadinessRecheckGate.Choices[0].Condition='{% true %}'},once);
 await behavioral('recheck-skips-fence','od-standby',()=>prepareFixture([notReady(),readyResult()],{midHook:afterFirstRead(m=>{m.store.get('mode').enabled.BOOL=false})}),prepareInput(),d=>{d.States.OdReadinessRecheckGate.Choices[0].Next='OdReadiness'},once);
 await behavioral('recheck-any-mode','od-standby',()=>prepareFixture([notReady(),readyResult()],{midHook:afterFirstRead(m=>{m.store.get('mode').state.S='degraded'})}),prepareInput(),d=>{const mo=modeOp(d.States.FenceOdReadiness.Arguments.TransactItems);assert.ok(mo.ConditionExpression.includes('#state IN (:s0)'));mo.ConditionExpression=mo.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');mo.ExpressionAttributeValues[':s1']={S:'degraded'}},once);
 await behavioral('recheck-maintenance','od-standby',()=>prepareFixture([notReady(),readyResult()],{midHook:afterFirstRead(m=>{m.store.set('maintenance',{pk:{S:'maintenance'}})})}),prepareInput(),d=>{const tx=d.States.FenceOdReadiness.Arguments.TransactItems;tx.splice(tx.findIndex(x=>x.ConditionCheck?.Key.pk.S==='maintenance'),1)},once);
 await behavioral('recheck-lease','od-standby',()=>prepareFixture([notReady(),readyResult()],{midHook:afterFirstRead(m=>{m.store.get('lock#runtime').owner.S='FOREIGN'})}),prepareInput(),d=>{removePart(lockOp(d.States.FenceOdReadiness.Arguments.TransactItems),'#owner = :owner');scrub(d.States.FenceOdReadiness.Arguments.TransactItems)},once);
 await behavioral('recheck-other-readiness','od-standby',()=>prepareFixture([readyResult()],{invocations:{OdReadinessRead:[readyResult()],OdEndToEndRead:[notReady(),readyResult()]}}),prepareInput(),d=>{d.States.OdEndToEndChoice.Choices.push({Condition:"{% $commandStatus='Failed' and $commandCode=75 %}",Next:'FenceOdEndToEnd'})},async(r,m,mut)=>assert.equal(sent(m,'OdEndToEnd')>1,mut));
 await behavioral('not-ready-attests','od-standby',()=>prepareFixture([notReady()]),prepareInput(),d=>{d.States.OdReadinessChoice.Choices[0].Condition="{% $commandCode=75 or ($commandStatus='Success' and $commandCode=0) %}"},async(r,m,mut)=>assert.equal(m.store.has('ready#'+OD),mut));
 await behavioral('recheck-starts-host','od-standby',()=>prepareFixture([notReady(),readyResult()]),prepareInput(),d=>{d.States.OdReadinessRecheckGate.Choices[0].Next='FenceStartOd'},async(r,m,mut)=>assert.equal(m.writes.filter(x=>x.operation==='startInstances').length>1,mut));
 await behavioral('recheck-counts-a-start','od-standby',()=>prepareFixture([notReady(),readyResult()]),prepareInput(),d=>{d.States.OdReadinessRecheckGate.Choices[0].Next='RecordStart'},async(r,m,mut)=>assert.equal(Number(m.store.get('day#2026-10-21').starts.N)>1,mut));
 await behavioral('document-latest','od-standby',()=>prepareFixture([readyResult()]),prepareInput(),d=>{d.States.OdReadiness.Arguments.DocumentVersion='$LATEST'},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
 await behavioral('document-stale-pin','od-standby',()=>prepareFixture([readyResult()]),prepareInput(),d=>{d.States.OdReadiness.Arguments.DocumentVersion='1'},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
}
// Two workflows on one store: the lease held during the wait, and losing the race to take it.
{
 const OD=vars.od_instance_id,lockOwner=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop(),Interruption='EC2 Spot Instance Interruption Warning';
 const collision=(ms=5000)=>()=>raceFixture([readyResult()],{ReadSsmOnline:async m=>foreignLease(m,ms),ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});
 const leaseCond=d=>d.States.OdReadinessLeaseRetryChoice.Choices[0];
 await behavioral('collision-ends-the-run','od-standby',collision(),prepareInput(),d=>{d.States.ReacquireReadiness.Catch[0].Next='Failed'},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
 await behavioral('collision-goes-straight-to-failure','od-standby',collision(),prepareInput(),d=>{d.States.ReacquireReadiness.Catch[0].Next='Failure'},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
 await behavioral('collision-retry-limit','od-standby',collision(3600000),prepareInput(),d=>{const c=leaseCond(d);assert.ok(c.Condition.includes('$odReadinessLeaseRetries<6 and '));c.Condition=c.Condition.replace('$odReadinessLeaseRetries<6 and ','')},async(r,m,mut)=>assert.equal(m.trace.filter(x=>x==='OdReadinessLeaseWait').length>5,mut));
 await behavioral('collision-counter-frozen','od-standby',collision(3600000),prepareInput(),d=>{d.States.OdReadinessLeaseRetry.Assign.odReadinessLeaseRetries=0},async(r,m,mut)=>assert.equal(m.trace.filter(x=>x==='OdReadinessLeaseWait').length>5,mut));
 await behavioral('collision-deadline','od-standby',()=>raceFixture([readyResult()],{ReadSsmOnline:async m=>foreignLease(m,3600000),ReacquireReadiness:async m=>{m.now+=1300000}},{holder:''}),prepareInput(),d=>{const c=leaseCond(d);assert.ok(c.Condition.includes(' and $millis()<$odBootAt+1200000'));c.Condition=c.Condition.replace(' and $millis()<$odBootAt+1200000','')},async(r,m,mut)=>assert.equal(m.trace.includes('OdReadinessLeaseWait'),mut));
 await behavioral('collision-skips-reacquire','od-standby',collision(),prepareInput(),d=>{d.States.OdReadinessLeaseWait.Next='FenceOdReadiness'},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
 await behavioral('collision-steals-the-lease','od-standby',collision(3600000),prepareInput(),d=>{const put=d.States.ReacquireReadiness.Arguments.TransactItems.find(x=>x.Put?.Item.pk.S==='lock#runtime').Put;delete put.ConditionExpression;delete put.ExpressionAttributeValues},async(r,m,mut)=>assert.equal(lockOwner(m)==='guard',!mut));
 await behavioral('collision-any-mode','od-standby',()=>raceFixture([readyResult()],{ReadSsmOnline:async m=>{m.store.get('mode').state.S='degraded'}},{holder:''}),prepareInput(),d=>{const mo=modeOp(d.States.ReacquireReadiness.Arguments.TransactItems);assert.ok(mo.ConditionExpression.includes('#state IN (:s0)'));mo.ConditionExpression=mo.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');mo.ExpressionAttributeValues[':s1']={S:'degraded'}},async(r,m,mut)=>assert.equal(m.trace.includes('FenceOdReadiness'),mut));
 await behavioral('collision-maintenance','od-standby',()=>raceFixture([readyResult()],{ReadSsmOnline:async m=>{m.store.set('maintenance',{pk:{S:'maintenance'}})}},{holder:''}),prepareInput(),d=>{const tx=d.States.ReacquireReadiness.Arguments.TransactItems;tx.splice(tx.findIndex(x=>x.ConditionCheck?.Key.pk.S==='maintenance'),1)},async(r,m,mut)=>assert.equal(m.trace.includes('FenceOdReadiness'),mut));
 {
  const mutant=readDoc('origin-guard'),put=mutant.States.Bootstrap.Arguments.TransactItems.find(x=>x.Put?.Item.pk.S==='lock#runtime').Put;delete put.ConditionExpression;delete put.ExpressionAttributeValues;
  const lease=async(doc)=>{const m=raceFixture([notReady(),readyResult()],{OdReadinessRead:async m=>{const now=m.now;await replay(doc,m,guardSignal(m,Interruption),1500,'guard');m.now=now}},{holder:raceSpot});await replay(readDoc('od-standby'),m,prepareInput(),1500);return m};
  const control=await lease(readDoc('origin-guard'));assert.equal(sent(control),2);controls++;
  const bad=await lease(mutant);assert.equal(sent(bad),1,'a stolen lease stops the wait');killed++;byType['behavioral-guard-steals-the-held-lease-proof']=1;
 }
 await behavioral('recovered-ignores-interruption','origin-guard',()=>{const m=raceFixture([readyResult()]);m.store.get('mode').state.S='failover-prep';m.o.odState='running';m.store.set('ready#'+OD,{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:td},validUntil:{N:String(fixed+600000)}});m.store.get('instance#'+raceSpot).interruptionAt={N:String(fixed)};return m},{trigger:'manual',scheduledTime:'manual-recovered',intent:'promote-od'},d=>{const c=d.States.StablePromotionPolicy.Choices[0];assert.ok(c.Condition.includes('$not($exists($holderRecord.interruptionAt))'));c.Condition=c.Condition.replace('$not($exists($holderRecord.interruptionAt))','true')},async(r,m,mut)=>assert.equal(m.calls.filter(x=>x.state==='Associate').length,mut?0:1));
 // #204: the recovered branch needs fewer than two failed refreshes on the holder (its ready# predates them).
 const failingChild=hf=>()=>{const m=raceFixture([readyResult()]);m.store.get('mode').state.S='failover-prep';m.o.odState='running';m.store.set('ready#'+OD,{pk:{S:'ready#'+OD},instanceId:{S:OD},sha:{S:vars.expected_image_sha},taskDefinition:{S:td},validUntil:{N:String(fixed+600000)}});m.store.get('instance#'+raceSpot).healthFailures={N:hf};return m};
 const recoveredChoice=d=>{const c=d.States.StablePromotionPolicy.Choices.filter(x=>x.Next.endsWith('AbortOdMode'));assert.equal(c.length,1);return c[0]},promoteInput={trigger:'manual',scheduledTime:'manual-recovered',intent:'promote-od'};
 const recoveredSwap=(from,to)=>d=>{const c=recoveredChoice(d);assert.ok(c.Condition.includes(from),from);c.Condition=c.Condition.replace(from,to)},associated=n=>async(r,m,mut)=>assert.equal(m.calls.filter(x=>x.state==='Associate').length,mut?1-n:n);
 await behavioral('recovered-ignores-health-failures','origin-guard',failingChild('2'),promoteInput,recoveredSwap(' and $not(($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2))',''),associated(1));
 await behavioral('recovered-health-threshold-one','origin-guard',failingChild('1'),promoteInput,recoveredSwap('$number($holderRecord.healthFailures.N)>=2','$number($holderRecord.healthFailures.N)>=1'),associated(0));
 await behavioral('recovered-health-threshold-three','origin-guard',failingChild('2'),promoteInput,recoveredSwap('$number($holderRecord.healthFailures.N)>=2','$number($holderRecord.healthFailures.N)>=3'),associated(1));
 // #204 window: StablePrepareChoice, on the mode and the day read again under the lease. The prepare records its start at the
 // run's Bootstrap, after the reads before the lease.
 const windowAt=(hf,{from='failover-prep',ago=-1}={})=>()=>{const m=raceFixture([readyResult()],{Bootstrap:x=>{preparing(x,ago<0?fixed+1:x.now-ago)}},{holder:raceSpot});m.store.get('mode').state.S=from;if(hf!==null)m.store.get('instance#'+raceSpot).healthFailures={N:hf};return m};
 const ecsWindow={trigger:'event',scheduledTime:'2026-10-21T09:00:00.000Z',event:{id:'MOCK-ecs-window',source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}}};
 const stableSwap=(from,to)=>d=>{const c=d.States.StablePrepareChoice.Choices[0];assert.ok(c.Condition.includes(from),from);c.Condition=c.Condition.replaceAll(from,to)};
 const left=own=>async(r,m,mut)=>assert.equal(m.trace.includes('StablePrepareOwns'),mut?!own:own);
 await behavioral('stable-prepare-stale-day','origin-guard',windowAt('2'),ecsWindow,stableSwap('$stableDay.','$tickDay.'),left(true));
 await behavioral('stable-prepare-stale-mode','origin-guard',windowAt('2',{from:'degraded'}),ecsWindow,stableSwap('$stableMode.state.S','$mode.state.S'),left(true));
 await behavioral('stable-prepare-no-health','origin-guard',windowAt('2'),ecsWindow,stableSwap(' or ($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2)',''),left(true));
 await behavioral('stable-prepare-health-one','origin-guard',windowAt('1'),ecsWindow,stableSwap('$number($holderRecord.healthFailures.N)>=2','$number($holderRecord.healthFailures.N)>=1'),left(false));
 await behavioral('stable-prepare-unbounded','origin-guard',windowAt('2',{ago:QUIESCE+60000}),ecsWindow,stableSwap(' and $millis()<$number($stableDay.odStartedAt.N)+4800000',''),left(false));
 await behavioral('stable-prepare-skipped','origin-guard',windowAt('2'),ecsWindow,d=>{d.States.ReadStableDay.Next='ReadHolderRecord'},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'spot-active':'failover-prep'));
 await behavioral('stable-prepare-owns-fails','origin-guard',windowAt('2'),ecsWindow,d=>{d.States.StablePrepareOwns.Next='Failure'},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'degraded':'failover-prep'));
 // StableIntentChoice: only a promote-spot reads again. A promote-od child sent through the re-read would be left to a prepare
 // it belongs to; a promote-spot sent past it would move the prepare back.
 await behavioral('stable-intent-any','origin-guard',()=>{const m=failingChild('2')();m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(fixed-60000)},odDeadline:{N:String(fixed+7140000)},starts:{N:'1'}});return m},promoteInput,d=>{d.States.StableIntentChoice.Default='ReadStableMode'},associated(1));
 await behavioral('stable-intent-skipped','origin-guard',windowAt('2'),ecsWindow,d=>{d.States.StableIntentChoice.Choices[0].Next='ReadHolderRecord'},left(true));
 await behavioral('duplicate-prepare-gate','od-standby',()=>{const m=raceFixture([notReady()]);m.store.get('mode').state.S='failover-prep';m.o.odState='running';return m},guardPrepareAt('dup'),d=>{const c=d.States.PrepareGate.Choices[0];c.Condition='{% true %}';const up=d.States.FailoverMode.Arguments.TransactItems.map(x=>x.Update??x.ConditionCheck).find(x=>x?.Key?.pk?.S==='mode');up.ConditionExpression=up.ConditionExpression.replace('#state IN (:s0, :s1)','#state IN (:s0, :s1, :s2)');up.ExpressionAttributeValues[':s2']={S:'failover-prep'}},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='startInstances'),mut));
}
// P3-a4: each condition of the orphan cleanup, the direct failure paths and the day-close protection.
{
 const od=vars.od_instance_id,guardInput=reconcile(null,'mutation-tick'),first=d=>d.States.Reconcile.Choices[0],recheck=d=>d.States.OrphanRecheck.Choices[0];
 const cleared=m=>m.store.get('mode').state.S==='degraded';const asExpected=async(r,m,mut)=>assert.equal(cleared(m),mut);
 // The quiet time runs from the later of the recorded start and an adoption (owned_since in the generator).
 const since=day=>`$max([$number(${day}.odStartedAt.N), $exists(${day}.adoptedAt.N) ? $number(${day}.adoptedAt.N) : 0])`;
 const dropFirst=(part)=>d=>{for(const c of [first(d)]){assert.ok(c.Condition.includes(part),part);c.Condition=c.Condition.replace(part,'true')}};
 const both=(from,to)=>d=>{for(const c of [first(d),recheck(d)]){assert.ok(c.Condition.includes(from),from);c.Condition=c.Condition.split(from).join(to)}};
 await behavioral('orphan-any-mode','origin-guard',()=>{const m=orphanFixture(QUIESCE,{holder:raceSpot,spots:[raceSpot],desired:1});m.store.get('mode').state.S='spot-active';return m},guardInput,d=>{dropFirst("$mode.state.S='failover-prep'")(d);const mo=d.States.OrphanDegraded.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;mo.ConditionExpression=mo.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');mo.ExpressionAttributeValues[':s1']={S:'spot-active'}},asExpected);
 await behavioral('orphan-holder-od','origin-guard',()=>orphanFixture(QUIESCE,{holder:od}),guardInput,both(`$holder!='${od}' and `,''),asExpected);
 await behavioral('orphan-no-quiet-time','origin-guard',()=>orphanFixture(1000),guardInput,d=>{for(const[c,day] of [[first(d),'$tickDay'],[recheck(d),'$orphanDay']]){const part=`$millis()>=${since(day)}+${QUIESCE}`;assert.ok(c.Condition.includes(part),part);c.Condition=c.Condition.replace(part,'true')}},asExpected);
 await behavioral('orphan-shorter-quiet-time','origin-guard',()=>orphanFixture(2700000),guardInput,d=>{for(const c of [first(d),recheck(d)])c.Condition=c.Condition.replace('+'+QUIESCE,'+2700000')},asExpected);
 await behavioral('orphan-recheck-holder','origin-guard',()=>orphanFixture(QUIESCE,{midHook:async(s,m)=>{if(s==='OrphanSnapshot')m.o.holder=od}}),guardInput,d=>{recheck(d).Condition=recheck(d).Condition.replace(`$holder!='${od}' and `,'')},asExpected);
 await behavioral('orphan-recheck-day','origin-guard',()=>orphanFixture(QUIESCE,{midHook:async(s,m)=>{if(s==='OrphanSnapshot')m.store.get('day#2026-10-21').odStartedAt.N=String(m.now)}}),guardInput,d=>{recheck(d).Condition=`{% true %}`},asExpected);
 await behavioral('orphan-transaction-day','origin-guard',()=>orphanFixture(QUIESCE,{midHook:async(s,m)=>{if(s==='OrphanDegraded')m.store.get('day#2026-10-21').odStartedAt.N=String(m.now)}}),guardInput,d=>{const up=d.States.OrphanDegraded.Arguments.TransactItems.find(x=>x.Update?.UpdateExpression?.includes('orphanClearedAt')).Update;delete up.ConditionExpression;delete up.ExpressionAttributeValues[':observed']},asExpected);
 await behavioral('orphan-any-lease','origin-guard',()=>{const m=orphanFixture();foreignLease(m,3600000);return m},guardInput,d=>{const put=d.States.Bootstrap.Arguments.TransactItems.find(x=>x.Put?.Item.pk.S==='lock#runtime').Put;delete put.ConditionExpression;delete put.ExpressionAttributeValues},asExpected);
 await behavioral('orphan-any-maintenance','origin-guard',()=>{const m=orphanFixture();m.store.set('maintenance',{pk:{S:'maintenance'}});return m},guardInput,d=>{d.States.ArmGate.Choices[0].Condition='{% true %}'},async(r,m,mut)=>assert.equal(r.error==='NotArmed',!mut));
 await behavioral('orphan-without-record','origin-guard',()=>{const m=orphanFixture();m.store.delete('day#2026-10-21');return m},guardInput,d=>{d.States.Reconcile.Choices=d.States.Reconcile.Choices.filter(c=>c.Next!=='ManualRecoveryRequired')},async(r,m,mut)=>assert.equal(r.error==='Runtime.ManualRecovery',!mut));
 await behavioral('orphan-read-error-keeps-the-lease','origin-guard',()=>orphanFixture(QUIESCE,{failAt:'OrphanReadDay'}),guardInput,d=>{d.States.OrphanReadDay.Catch[0].Next='Failed'},async(r,m,mut)=>assert.equal(m.store.has('lock#runtime'),mut));
 await behavioral('orphan-gate-holds-the-lease','origin-guard',()=>orphanFixture(QUIESCE,{midHook:async(s,m)=>{if(s==='OrphanReadTaskDefinition')m.o.badSha=true}}),guardInput,d=>{d.States.OrphanSnapshotGate.Default='Failed'},async(r,m,mut)=>assert.equal(m.store.has('lock#runtime'),mut));
 const pending=m=>{const c=m.call;m.call=async(res,a,s)=>{const x=await c(res,a,s);if(s==='PollBoot')x.Reservations[0].Instances[0].State.Name='pending';return x};return m};
 const silent=m=>{const c=m.call;m.call=async(res,a,s)=>{if(s==='ReadSsmOnline'){m.calls.push({state:s});return {InstanceInformationList:[]}}return c(res,a,s)};return m};
 const fresh=()=>raceFixture([readyResult()],{},{holder:'',spots:[],desired:0});
 await behavioral('boot-limit-no-cleanup','od-standby',()=>pending(fresh()),prepareInput(),d=>{d.States.BootChoice.Default='Failed'},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'failover-prep':'degraded'));
 await behavioral('online-limit-no-cleanup','od-standby',()=>silent(fresh()),prepareInput(),d=>{d.States.SsmOnlineChoice.Default='Failed'},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'failover-prep':'degraded'));
 const dayClose=doc=>{const c=doc.States.FailureModeChoice.Choices[0];c.Condition="{% $failedMode.state.S in ['failover-prep','failback','day-close'] %}";const up=doc.States.MarkDegraded.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;if(!up.ConditionExpression.includes(':s2')){up.ConditionExpression=up.ConditionExpression.replace('#state IN (:s0, :s1)','#state IN (:s0, :s1, :s2)');up.ExpressionAttributeValues[':s2']={S:'day-close'}}return doc};
 {const a=await crossedClose();assert.equal(a.closeResult.status,'PASS');assert.equal(a.m.store.get('mode').state.S,'off');controls++;const b=await crossedClose(dayClose(readDoc('od-standby')));assert.notEqual(b.closeResult.status,'PASS');assert.equal(b.m.store.get('mode').state.S,'degraded');killed++;byType['behavioral-standby-overwrites-close']=1}
 await behavioral('standby-transaction-accepts-close','od-standby',()=>{const m=fresh();m.o.failAt='SetDesiredSha';m.o.midHook=async(s,m)=>{if(s==='MarkDegraded')m.store.get('mode').state.S='day-close'};return m},prepareInput(),d=>{const up=d.States.MarkDegraded.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;up.ConditionExpression=up.ConditionExpression.replace('#state IN (:s0, :s1)','#state IN (:s0, :s1, :s2)');up.ExpressionAttributeValues[':s2']={S:'day-close'}},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'degraded':'day-close'));
 await behavioral('guard-overwrites-close','origin-guard',()=>{const m=orphanFixture(0,{holder:raceSpot,spots:[raceSpot],desired:1,failAt:'StopStray'});m.store.get('mode').state.S='day-close';return m},guardInput,d=>{d.States.FailureModeChoice.Choices[0].Condition="{% $failedMode.state.S in ['failover-prep','failback','day-close'] %}";const up=d.States.MarkDegraded.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;up.ExpressionAttributeValues[':s2']={S:'day-close'}},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'degraded':'day-close'));
 await behavioral('park-cannot-degrade-close','origin-guard',()=>{const m=orphanFixture(0,{holder:'',spots:[],desired:0,odState:'stopped',odPublic:false,failAt:'Associate',error:'Ec2.UnauthorizedOperation'});m.store.get('mode').state.S='day-close';return m},{trigger:'manual',scheduledTime:'mutation-park',intent:'park-od'},d=>{d.States.FailureModeChoice.Choices[0].Condition="{% $failedMode.state.S in ['failover-prep','failback'] %}"},async(r,m,mut)=>assert.equal(m.store.get('mode').state.S,mut?'day-close':'degraded'));
}
// Failure ownership: removing it must cancel a live prepare in a real interleaving.
{
 const noOwner=doc=>{doc.States.FailureModeChoice.Choices[0].Condition="{% $failedMode.state.S in ['failover-prep','failback'] %}";return doc};
 // The second prepare reaches Failure only when the peer check does not apply; removed here, so ownership alone decides.
 const noPeer=doc=>{doc.States.FailoverMode.Catch=[{ErrorEquals:['States.ALL'],Next:'Failure'}];return doc};
 const readHoldRun=(standby)=>raceFixture([readyResult()],{PollBoot:async m=>{m.seen=await failingRun(m,'ReadHold',()=>replay(standby,m,{trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-ecs',source:'aws.ecs','detail-type':'ECS Task State Change',detail:{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}}},1500,'event'))},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});
 {const a=await racingPrepares();assert.equal(a.firstResult.status,'PASS');controls++;const b=await racingPrepares(readDoc('od-standby'),noOwner(noPeer(readDoc('od-standby'))));assert.equal(b.firstResult.status,'FAIL');assert.equal(b.m.afterSecond,'degraded');killed++;byType['behavioral-second-prepare-cancels-first']=1}
 {const m=readHoldRun(readDoc('od-standby'));await replay(readDoc('od-standby'),m,prepareInput(),3000);assert.equal(m.seen.mode,'failover-prep');controls++;const n=readHoldRun(noOwner(readDoc('od-standby')));await replay(readDoc('od-standby'),n,prepareInput(),3000);assert.equal(n.seen.mode,'degraded');killed++;byType['behavioral-event-run-cancels-prepare']=1}
 const tickFailure=(guardDoc)=>{const m=raceFixture([readyResult()],{PollBoot:async m=>{m.seen=await failingRun(m,'ReadAddress',()=>replay(guardDoc,m,{trigger:'manual',scheduledTime:'mutation-owner-tick',intent:'reconcile'},1500,'guard'))},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});return m};
 {const a=tickFailure(readDoc('origin-guard'));await replay(readDoc('od-standby'),a,prepareInput(),3000);assert.equal(a.seen.mode,'failover-prep');controls++;const d=readDoc('origin-guard');d.States.FailureModeChoice.Choices[0].Condition="{% $failedMode.state.S in ['failover-prep','failback'] %}";const b=tickFailure(d);await replay(readDoc('od-standby'),b,prepareInput(),3000);assert.equal(b.seen.mode,'degraded');killed++;byType['behavioral-guard-cancels-prepare']=1}
 {const a=raceFixture([readyResult()],{},{holder:'',spots:[],desired:0,failAt:'SetDesiredSha'});await replay(readDoc('od-standby'),a,prepareInput(),3000);assert.equal(a.store.get('mode').state.S,'degraded');controls++;const d=readDoc('od-standby');d.States.FailoverMode.Assign={ownsMode:false};const b=raceFixture([readyResult()],{},{holder:'',spots:[],desired:0,failAt:'SetDesiredSha'});await replay(d,b,prepareInput(),3000);assert.equal(b.store.get('mode').state.S,'failover-prep');killed++;byType['behavioral-owner-loses-cleanup']=1}
 {const leak=(guardDoc)=>{const m=raceFixture([readyResult()],{PollBoot:async m=>{m.seen=await failingRun(m,'ReadLaunchDay',()=>replay(guardDoc,m,{trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-launch',source:'aws.autoscaling','detail-type':'EC2 Instance Launch Successful',detail:{AutoScalingGroupName:vars.asg_name,EC2InstanceId:'i-00000000000000003'}}},1500,'launch'))},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});return m};const a=leak(readDoc('origin-guard'));const ra=await replay(readDoc('od-standby'),a,prepareInput(),3000);assert.equal(ra.status,'PASS');controls++;const d=readDoc('origin-guard');d.States.ReadLaunchDay.Catch[0].Next='Failed';const b=leak(d);const rb=await replay(readDoc('od-standby'),b,prepareInput(),3000);assert.equal(rb.status,'FAIL');assert.equal(b.store.get('mode').state.S,'failover-prep');killed++;byType['behavioral-read-keeps-the-lease']=1}
}
// P3-a5: close ownership and lease cleanup, each condition alone against a real replay.
{
 const closeDoc=(edit)=>{const d=readDoc('day-close');edit(d);return d},cMode=m=>m.store.get('mode').state.S,cLease=m=>m.store.get('lock#runtime')?.owner?.S?.split(':').pop();
 const closeBehavior=async(label,factory,edit,safety)=>{const a=factory();const ra=await replay(readDoc('day-close'),a,closeInput(a),3000,'close');await safety(ra,a,false);controls++;const b=factory();const rb=await replay(closeDoc(edit),b,closeInput(b),3000,'close');await safety(rb,b,true);killed++;byType['behavioral-'+label]=1};
 const prepareThenFail=(closeEdit)=>async()=>{const doc=closeEdit?closeDoc(closeEdit):readDoc('day-close');let seen;const m=raceFixture([readyResult()],{PollBoot:async m=>{seen=await failingRun(m,'ReadAddress',()=>replay(doc,m,closeInput(m),3000,'pre'))},ReadOdPromotion:async m=>{m.o.spotState='shutting-down';await guardPromote(m)}},{holder:''});await replay(readDoc('od-standby'),m,prepareInput(),3000);return seen};
 {assert.equal((await prepareThenFail()()).mode,'failover-prep');controls++;assert.equal((await prepareThenFail(d=>{d.States.FailureModeChoice.Choices[0].Condition="{% $failedMode.state.S in ['failover-prep','failback','day-close'] %}";const mo=d.States.ReacquireFailure.Arguments.TransactItems.find(x=>x.ConditionCheck?.Key.pk.S==='mode').ConditionCheck;mo.ConditionExpression=mo.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');mo.ExpressionAttributeValues[':s1']={S:'failover-prep'};const up=d.States.MarkDegraded.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;up.ConditionExpression=up.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');up.ExpressionAttributeValues[':s1']={S:'failover-prep'};const l=d.States.FailureLeaseChoice.Choices;l[0].Condition=l[0].Condition.replace(" and $failedMode.state.S='day-close'",'');l[2].Condition=l[2].Condition.replace(" and $failedMode.state.S='day-close'",'')})()).mode,'degraded');killed++;byType['behavioral-pre-close-failure-degrades-prepare']=1}
 {const lost=()=>lostResponse(closing(closeFixture({childNoChange:false})));await closeBehavior('lost-response-not-proved',lost,d=>{d.States.CloseOutcome.Choices[0].Next='Failed'},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'))}
 await closeBehavior('another-owner-claimed',()=>{const m=closeFixture({childNoChange:false});const md=m.store.get('mode');md.state.S='day-close';md.closeOwner={S:'arn:x:execution:MOCK:first'};md.closeUntil={N:String(fixed+3600000)};return closing(m)},d=>{d.States.CloseOutcome.Choices[0].Condition="{% $closeRead.state.S='day-close' %}"},async(r,m,mut)=>assert.equal(m.writes.some(x=>x.operation==='setDesiredCapacity'),mut));
 await closeBehavior('owner-window-ignored',()=>{const m=closeFixture({childNoChange:false});const md=m.store.get('mode');md.state.S='day-close';md.closeOwner={S:'arn:x:execution:MOCK:first'};md.closeUntil={N:String(fixed+3600000)};return closing(m)},d=>{const up=d.States.CloseMode.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;up.ConditionExpression=up.ConditionExpression.replace(' AND (#state <> :close OR attribute_not_exists(closeUntil) OR closeUntil < :nowMs)','')},async(r,m,mut)=>assert.equal(m.store.get('mode').closeOwner.S==='arn:x:execution:MOCK:first',!mut));
 await closeBehavior('owner-not-recorded',()=>lostResponse(closing(closeFixture({childNoChange:false}))),d=>{const up=d.States.CloseMode.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;up.UpdateExpression='SET #state = :close, closeUntil = :writeUntil';delete up.ExpressionAttributeValues[':me']},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
 const badFinal=()=>closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadTaskDefinition'&&!x.bad){x.bad=true;x.o.badSha=true}});
 await closeBehavior('final-gate-keeps-the-lease',badFinal,d=>{d.States.FinalSnapshotGate.Default='Failed'},async(r,m,mut)=>assert.equal(cLease(m),mut?'close':undefined));
 await closeBehavior('final-gate-skipped',badFinal,d=>{d.States.FinalSnapshotGate.Choices[0].Condition='{% true %}'},async(r,m,mut)=>assert.equal(m.trace.includes('FinalInvariant'),mut));
 await closeBehavior('final-invariant-skipped',()=>closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='FinalReadAddress'&&!x.moved){x.moved=true;x.o.holder=''}}),d=>{d.States.FinalInvariant.Choices[0].Condition='{% true %}'},async(r,m,mut)=>assert.equal(cMode(m),mut?'off':'degraded'));
 await closeBehavior('park-limit-no-cleanup',()=>closing(closeFixture({childNoChange:true})),d=>{d.States.ParkChoice.Default='Failed'},async(r,m,mut)=>assert.equal(cMode(m),mut?'day-close':'degraded'));
 await closeBehavior('busy-limit-no-cleanup',()=>{const m=closeFixture({midHook:async(s,x)=>{if(s==='ReadFailureLease'||s==='Failure')x.store.delete('lock#runtime')}});foreignLease(m,9000000);return m},d=>{d.States.BootstrapBusy.Default='Failed'},async(r,m,mut)=>assert.equal(cMode(m),mut?'day-close':'degraded'));
 await closeBehavior('reacquire-no-cleanup',()=>closing(closeFixture({childNoChange:false,failAt:'ReacquireFinal'})),d=>{d.States.ReacquireFinal.Catch.find(c=>c.ErrorEquals.includes('States.ALL')).Next='Failed'},async(r,m,mut)=>assert.equal(cMode(m),mut?'day-close':'degraded'));
 await closeBehavior('foreign-lease-deleted',()=>{const m=closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='ReacquireFinal'&&!x.taken){x.taken=true;foreignLease(x,9000000)}});return m},d=>{d.States.FailureLeaseChoice.Default='ReacquireFailure';const put=d.States.ReacquireFailure.Arguments.TransactItems.find(x=>x.Put?.Item.pk.S==='lock#runtime').Put;delete put.ConditionExpression;delete put.ExpressionAttributeValues},async(r,m,mut)=>assert.equal(cLease(m)==='guard',!mut));
 await closeBehavior('failed-release-is-success',()=>closing(closeFixture({childNoChange:false}),async(s,x)=>{if(s==='OffMode')x.off=true;if(s==='Release'&&x.off&&!x.gone){x.gone=true;x.store.set('maintenance',{pk:{S:'maintenance'}})}}),d=>{d.States.Release.Catch[0].Next='EndChoice'},async(r,m,mut)=>assert.equal(r.status,mut?'PASS':'FAIL'));
 await closeBehavior('failure-tx-accepts-prepare','x'.length?()=>{const m=closing(closeFixture({childNoChange:false,failAt:'ScaleZero',midHook:async(s,x)=>{if(s==='MarkDegraded')x.store.get('mode').state.S='failover-prep'}}));return m}:null,d=>{const up=d.States.MarkDegraded.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='mode').Update;up.ConditionExpression=up.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');up.ExpressionAttributeValues[':s1']={S:'failover-prep'}},async(r,m,mut)=>assert.equal(cMode(m),mut?'degraded':'failover-prep'));
}
// P3-a6 lease hand-off. Decision mutants: every clause of every wait decision, one at a time, must let a refused case wait.
{
 const clauses=n=>{const w=n[0].toLowerCase()+n.slice(1)+'LeaseWaits';return ['$'+w+'<6','$redrive=0','$millis()+20000+120000<$writeUntil','$maintenanceNow=false',"$childArn!=''",'$leaseNow.owner.S=$childArn','$number($leaseNow.expiresAt.N)>$millis()',
  '$modeNow.enabled.BOOL=true','$modeNow.scope.S=$mode.scope.S','$modeNow.approvalRef.S=$mode.approvalRef.S','$modeNow.armedUntil.S=$mode.armedUntil.S','$toMillis($modeNow.armedUntil.S)>$millis()+20000']};
 for(const[name,table]of Object.entries(LEASE_HANDOFF))for(const n of Object.keys(table)){
  const own=[...clauses(n),...(name==='day-close'?['$modeNow.closeOwner.S=$states.context.Execution.Id']:[])];
  const unmutated=handoffDecisions(readDoc(name),name,n);for(const[label,edit]of unmutated.refused)assert.equal(await unmutated.decide(edit),false,n+' control '+label);controls++;
  for(const part of [...own,'MODE_STATE']){const doc=readDoc(name),c=doc.States[n+'LeaseWaitChoice'].Choices[0];
   const target=part==='MODE_STATE'?c.Condition.match(/\$modeNow\.state\.S in \[[^\]]*\]/)[0]:part;assert.ok(c.Condition.includes(target),n+' '+target);c.Condition=c.Condition.replace(target,'true');
   const d=handoffDecisions(doc,name,n);const flipped=[];for(const[label,edit]of d.refused)if(await d.decide(edit))flipped.push(label);
   assert.ok(flipped.length>0,'decision mutant survived: '+n+' without '+target);killed++;byType['handoff-decision']=(byType['handoff-decision']??0)+1}
 }
 // Behavioural mutants on concurrent runs: the scenario each one is aimed at must notice it.
 const hb=async(label,name,scenario,edit,safety)=>{const a=await scenario(readDoc(name));await safety(a,false);controls++;const doc=readDoc(name);edit(doc);const b=await scenario(doc);await safety(b,true);killed++;byType['handoff-'+label]=1};
 const weaken=(d,n,part)=>{const c=d.States[n+'LeaseWaitChoice'].Choices[0];assert.ok(c.Condition.includes(part),part);c.Condition=c.Condition.replace(part,'true')};
 const run=(m,over)=>closeHandoff(m,over).then(r=>({...r,m}));
 const atRead=(doc,edit,extra={})=>{let done=false;return run(odHeldClose(extra),{doc,release:(s,c,x)=>{if(s==='ReacquireCloseLeaseRead'&&!done){done=true;edit(x)}return false}})};
 const held=doc=>run(odHeldClose(),{doc,release:(s,c)=>s==='ReacquireClose'&&c===2});
 const never=doc=>run(odHeldClose(),{doc});
 const foreign=doc=>run(odHeldClose({midHook:async(s,x)=>{if(s==='ReadPark'&&!x.taken){x.taken=true;foreignLease(x,600000)}}}),{doc,start:'never'});
 const childFails=doc=>{const m=odHeldClose();let f=false;const before=m.o.midHook;m.o.midHook=async(s,x)=>{if(before)await before(s,x);if(s==='StableReadRds'&&(!f||x.attempt)){f=true;throw Object.assign(Error('mock child read failure, on every READ_RETRY attempt'),{awsError:'States.TaskFailed'})}};return run(m,{doc,release:(s,c)=>s==='ReacquireClose'&&c===2})};
 const access=doc=>run(odHeldClose({failAt:'ReacquireClose',error:'DynamoDb.AccessDeniedException'}),{doc,start:'never'});
 const readFails=doc=>run(odHeldClose({failAt:'ReacquireCloseLeaseRead'}),{doc});
 const waited=(r,mut)=>assert.equal(r.waits('ReacquireClose')>0,mut);
 const C='ReacquireClose',T0=Date.parse('2026-10-21T09:00:00.000Z');
 await hb('catches-every-error','day-close',access,d=>{d.States[C].Catch[0].ErrorEquals=['States.ALL']},async(r,mut)=>assert.equal(r.m.calls.some(x=>x.state===C+'LeaseRead'),mut));
 await hb('ignores-owner','day-close',foreign,d=>weaken(d,C,'$leaseNow.owner.S=$childArn'),waited);
 await hb('ignores-expiry','day-close',doc=>atRead(doc,x=>{x.store.get('lock#runtime').expiresAt.N=String(x.now-1)}),d=>weaken(d,C,'$number($leaseNow.expiresAt.N)>$millis()'),waited);
 await hb('ignores-maintenance','day-close',doc=>atRead(doc,x=>{x.store.set('maintenance',{pk:{S:'maintenance'}})}),d=>weaken(d,C,'$maintenanceNow=false'),waited);
 await hb('ignores-arming','day-close',doc=>atRead(doc,x=>{x.now=Date.parse(x.store.get('mode').armedUntil.S)-10000},{armedForMs:3600000}),d=>weaken(d,C,'$toMillis($modeNow.armedUntil.S)>$millis()+20000'),waited);
 await hb('ignores-re-arming','day-close',doc=>atRead(doc,x=>{x.store.get('mode').armedUntil.S=new Date(x.now+7200000).toISOString()}),d=>weaken(d,C,'$modeNow.armedUntil.S=$mode.armedUntil.S'),waited);
 await hb('ignores-approval','day-close',doc=>atRead(doc,x=>{x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'}),d=>weaken(d,C,'$modeNow.approvalRef.S=$mode.approvalRef.S'),waited);
 await hb('ignores-close-owner','day-close',doc=>atRead(doc,x=>{x.store.get('mode').closeOwner.S='arn:x:execution:MOCK:other-close'}),d=>weaken(d,C,'$modeNow.closeOwner.S=$states.context.Execution.Id'),waited);
 await hb('ignores-window','day-close',doc=>atRead(doc,x=>{x.now=T0+vars.write_window_ms-30000}),d=>weaken(d,C,'$millis()+20000+120000<$writeUntil'),waited);
 await hb('unbounded','day-close',never,d=>weaken(d,C,'$reacquireCloseLeaseWaits<6'),async(r,mut)=>assert.equal(r.waits(C)===6,!mut));
 await hb('exhaustion-skips-failure','day-close',never,d=>{d.States[C+'LeaseWaitChoice'].Default='Failed'},async(r,mut)=>assert.equal(r.m.trace.slice(r.m.trace.lastIndexOf(C+'LeaseWaitChoice')).includes('ReadFailureMode'),!mut));
 await hb('ignores-mode-state','day-close',childFails,d=>weaken(d,C,'$modeNow.state.S in ["day-close"]'),async(r,mut)=>assert.equal(r.waits(C)>1,mut));
 await hb('read-error-waits','day-close',readFails,d=>{d.States[C+'LeaseRead'].Catch[0].Next=C+'LeaseWaitCount'},waited);
 await hb('no-child-arn','day-close',held,d=>{delete d.States.ParkEip.Assign},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
 await hb('final-not-waiting','day-close',doc=>run(odHeldClose(),{doc,start:'ReadNightRds',release:(s,c)=>s==='ReacquireFinal'&&c===2}),d=>{d.States.ReacquireFinal.Catch=[d.States.ReacquireFinal.Catch[1]]},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
 const open=doc=>{const m=fixture({childNoChange:true});return handoff({doc,m,input:{trigger:'manual',scheduledTime:'manual-open'},start:'PollPromotion',childInput:{trigger:'manual',scheduledTime:'manual-open-PromoteSpot',intent:'promote-spot',target:'i-00000000000000002'},hold:'VerifyAddress',release:(s,c)=>s==='ReacquireSmoke'&&c===2}).then(r=>({...r,m}))};
 await hb('open-no-child-arn','day-open',open,d=>{delete d.States.PromoteSpot.Assign},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
 await hb('open-not-waiting','day-open',open,d=>{d.States.ReacquireSmoke.Catch=[d.States.ReacquireSmoke.Catch[1]]},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
 const standby=doc=>{const m=raceFixture([readyResult()],{ReadOdPromotion:async m=>{m.o.spotState='shutting-down'}},{holder:raceSpot});return handoff({doc,m,input:prepareInput(),start:'ReadOdPromotion',childInput:{trigger:'manual',scheduledTime:'manual-standby-PromoteOd',intent:'promote-od'},hold:'VerifyAddress',release:(s,c)=>s==='ReacquireE2e'&&c===2}).then(r=>({...r,m}))};
 await hb('standby-no-child-arn','od-standby',standby,d=>{delete d.States.PromoteOd.Assign},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
 await hb('standby-not-waiting','od-standby',standby,d=>{d.States.ReacquireE2e.Catch=[d.States.ReacquireE2e.Catch[1]]},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
 await hb('standby-mode-before-child','od-standby',standby,d=>{const c=d.States.ReacquireE2eLeaseWaitChoice.Choices[0];assert.ok(c.Condition.includes('["failover-prep","od-active"]'));c.Condition=c.Condition.replace('["failover-prep","od-active"]','["od-active"]')},async(r,mut)=>assert.equal(r.parent.status,mut?'FAIL':'PASS'));
}
// REHEARSAL-20261129 spot-recovered. Decision mutants: each clause of the two decisions, replaced alone by true, must let a case
// that is not a finished abort end SUCCEEDED (the scenarios of the suite, on the real origin-guard and od-standby definitions).
{
 const OD=vars.od_instance_id,other=(()=>{const p=recoveredPromotion(raceSpot);p.target.S='i-00000000000000009';return p})();
 const atSecondRead=(edit)=>m=>{const prev=m.o.midHook;m.o.midHook=async(s,x)=>{if(prev)await prev(s,x);if(s==='ReadRecoveryModeAgain')edit(x)}};
 const premode=(edit)=>({hook:m=>{const md=m.store.get('mode');md.state.S='spot-active';md.updatedAt={N:String(m.now)};edit(md);m.o.odState='stopped';m.o.odPublic=false}});
 const cases={
  'od-running':{stop:false},'od-running-public-off':{stop:false,after:m=>{m.o.odPublic=false}},'od-public':{after:m=>{m.o.odPublic=true}},'holder-not-running':{after:m=>{m.o.spotState='stopped'}},'holder-not-inservice':{after:m=>{m.o.spotNeverReady=true}},
  'promotion-holder':{promotion:recoveredPromotion(OD)},'promotion-holder-only':{promotion:(()=>{const p=recoveredPromotion(raceSpot);p.holder.S=OD;return p})()},'promotion-target':{promotion:other},'lease-held':{after:m=>foreignLease(m,3600000)},
  'mode-state-changes':{after:atSecondRead(x=>{x.store.get('mode').state.S='day-close'})},'mode-approval-changes':{after:atSecondRead(x=>{x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'})},
  'mode-keeps-changing':{after:atSecondRead(x=>{x.store.get('mode').updatedAt={N:String(x.now+1)}})},
  'stale-spot-active':premode(md=>{md.updatedAt={N:String(fixed-1)}}),'other-approval':premode(md=>{md.approvalRef.S='ANOTHER-APPROVAL'}),
  'other-arming':{rehearsal:true,...premode(md=>{md.armedUntil.S=new Date(fixed+7200000).toISOString()})}};
 const recovered=({r,m})=>r.status==='PASS'&&m.trace.at(-1)==='SpotRecovered';
 for(const[label,opts]of Object.entries(cases)){assert.equal(recovered(await spotRecovered(readDoc('od-standby'),opts)),false,'spot-recovered control '+label);controls++}
 const clauses={SpotRecoveredChoice:["$recoveryModeNow.state.S='spot-active'",'$recoveryModeNow.approvalRef.S=$recoveryMode.approvalRef.S','$recoveryModeNow.updatedAt.N=$recoveryMode.updatedAt.N',
   "$holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId","$instances[InstanceId=$holder][0].State.Name='running'","$instances[InstanceId='"+OD+"'][0].State.Name='stopped'",'$odPublic=false',
   '$recoveryPromotion.holder.S=$holder','$recoveryPromotion.target.S=$holder','($not($exists($recoveryLease.pk.S)) or $number($recoveryLease.expiresAt.N)<=$millis())'],
  RecoveryModeChoice:['$recoveryMode.approvalRef.S=$mode.approvalRef.S',"($mode.scope.S='production' or $recoveryMode.armedUntil.S=$mode.armedUntil.S)",'$number($recoveryMode.updatedAt.N)>=$promoteAt']};
 for(const[n,parts]of Object.entries(clauses))for(const part of parts){const doc=readDoc('od-standby'),c=doc.States[n].Choices[0];assert.ok(c.Condition.includes(part),n+' '+part);c.Condition=c.Condition.replace(part,'true');
  const flipped=[];for(const[label,opts]of Object.entries(cases))if(recovered(await spotRecovered(doc,opts)))flipped.push(label);
  assert.ok(flipped.length>0,'spot-recovered decision mutant survived: '+n+' without '+part);killed++;byType['spot-recovered-decision']=(byType['spot-recovered-decision']??0)+1}
 // Behavioural: the abort branch must never lead on to the end-to-end check, and the decision must not succeed by default.
 for(const[label,edit]of [['abort-continues-promotion',d=>{d.States.SpotRecoveredChoice.Choices[0].Next='FenceReacquireE2e'in d.States?'FenceReacquireE2e':'ReacquireE2e'}],['default-succeeds',d=>{d.States.SpotRecoveredChoice.Default='SpotRecovered'}]]){
  const doc=readDoc('od-standby');edit(doc);const a=await spotRecovered(doc);const b=await spotRecovered(doc,{stop:false});
  assert.ok(label==='default-succeeds'?recovered(b):!recovered(a),'spot-recovered behaviour mutant survived: '+label);killed++;byType['spot-recovered-'+label]=1}
}
// The database start (REHEARSAL-20261115): each status polled again and each bound of the wait, removed alone, must change a real replay.
{
 const open={trigger:'manual',scheduledTime:'manual-rds-mutation'},wait=d=>d.States.RdsAvailable.Choices[1],go=d=>d.States.RdsAvailable.Choices[0];
 const cut=(c,part)=>{assert.ok(c.Condition.includes(part),part);c.Condition=c.Condition.replace(part,'')};
 const LIST='$dbStatus in '+JSON.stringify(RDS_START_PENDING).replaceAll('"',"'")+' and ',COUNT='$polls<40 and ',WALL=' and $millis()<$rdsWaitUntil',LATE=' and $millis()<=$rdsWaitUntil';
 const observed=[...Array(6).fill('starting'),'configuring-enhanced-monitoring'],opens=async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS');
 // Without either status the open ends where REHEARSAL-20261115 did.
 await behavioral('rds-start-without-monitoring','day-open',()=>rdsStart([...observed,'available']),open,d=>cut(wait(d),",'configuring-enhanced-monitoring'"),opens);
 await behavioral('rds-start-without-backup','day-open',()=>rdsStart([...observed,'backing-up','available']),open,d=>cut(wait(d),",'backing-up'"),opens);
 await behavioral('rds-start-any-status','day-open',()=>rdsStart(['starting','failed']),open,d=>cut(wait(d),LIST),async(r,m,mut)=>assert.equal(rdsPolls(m)>2,mut));
 await behavioral('rds-start-default-waits','day-open',()=>rdsStart(['failed']),open,d=>{d.States.RdsAvailable.Default='WaitRds'},async(r,m,mut)=>assert.equal(r.status,mut?'LIMIT':'FAIL'));
 await behavioral('rds-start-without-upgrade','day-open',()=>rdsStart(['starting','upgrading','available']),open,d=>cut(wait(d),",'upgrading'"),opens);
 for(const status of RDS_START_PENDING)await behavioral('rds-start-opens-at-'+status,'day-open',()=>rdsStart([status]),open,d=>{const c=go(d);assert.ok(c.Condition.includes("$dbStatus='available'"));c.Condition=c.Condition.replace("$dbStatus='available'","$dbStatus in ['available','"+status+"']")},async(r,m,mut)=>assert.equal(m.trace.includes('OpenMode'),mut));
 await behavioral('rds-start-poll-limit','day-open',()=>rdsStart(['backing-up'],{onPoll:async(n,m)=>{m.now-=30000}}),open,d=>cut(wait(d),COUNT),async(r,m,mut)=>{assert.equal(r.status,mut?'LIMIT':'FAIL');if(!mut)assert.equal(rdsPolls(m),40)});
 await behavioral('rds-start-deadline','day-open',()=>rdsStart(['configuring-enhanced-monitoring'],{onPoll:async(n,m)=>{m.now+=420000}}),open,d=>cut(wait(d),WALL),async(r,m,mut)=>assert.equal(rdsPolls(m)>3,mut));
 await behavioral('rds-start-late-available','day-open',()=>rdsStart(['configuring-enhanced-monitoring','available'],{onPoll:async(n,m)=>{if(n===2)m.now+=1200001}}),open,d=>cut(go(d),LATE),async(r,m,mut)=>assert.equal(m.trace.includes('OpenMode'),mut));
 await behavioral('rds-start-twice','day-open',()=>rdsStart([...observed,'available']),open,d=>{wait(d).Next='FenceStartRds'},async(r,m,mut)=>assert.equal(m.writes.filter(x=>x.operation==='startDBInstance').length>1,mut));
}
// Delivered events no run acts on (A-1, A-2). Each part of the two decisions, removed or made true alone, must change a real replay:
// an ignored event fails again, or a holder loss, an undeliverable event or a notice outside day-close is ignored.
{
 const prod=(state='spot-active')=>{const m=md(state);m.scope.S='production';delete m.armedUntil;return m};
 const event=(source,type,detail)=>({trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-'+type.replace(/ /g,'-'),source,'detail-type':type,detail}});
 const terminate=event('aws.autoscaling','EC2 Instance-terminate Lifecycle Action',{AutoScalingGroupName:vars.asg_name,EC2InstanceId:SPOT});
 const odChange=event('aws.ec2','EC2 Instance State-change Notification',{'instance-id':vars.od_instance_id,state:'running'});
 const ignore=d=>d.States.PrepareGate.Choices.find(c=>c.Next==='EventIgnored');
 const swap=(c,from,to)=>{assert.ok(from.test(c.Condition),String(from));c.Condition=c.Condition.replace(from,to)};
 const ignoredWhen=async(r,m,mut)=>{assert.equal(r.status==='PASS'&&m.trace.at(-1)==='EventIgnored',mut);assert.equal(m.writes.length,0)};
 const standby=(state,extra={})=>()=>fixture({mode:prod(state),desired:1,spots:[SPOT],holder:SPOT,...extra});
 await behavioral('event-ignored-removed','od-standby',standby('spot-active'),odChange,d=>{d.States.PrepareGate.Choices=d.States.PrepareGate.Choices.filter(c=>c.Next!=='EventIgnored')},async(r,m,mut)=>ignoredWhen(r,m,!mut));
 await behavioral('event-ignored-any-mode','od-standby',standby('failover-prep'),terminate,d=>swap(ignore(d),/\$mode\.state\.S='day-close'/,'true'),ignoredWhen);
 await behavioral('event-ignored-holder-loss','od-standby',standby('spot-active',{hold:true}),terminate,d=>swap(ignore(d),/\$not\(.*\) or \$mode\.state\.S='day-close'/s,'true'),ignoredWhen);
 await behavioral('event-ignored-undelivered','od-standby',standby('spot-active'),event('evil','EC2 Instance State-change Notification',{'instance-id':vars.od_instance_id}),d=>swap(ignore(d),/^\{% \$request\.trigger='event' and \(.*?\) and \(\$not\(/s,"{% $request.trigger='event' and (true) and ($not("),ignoredWhen);
 const closeSignal=d=>d.States.SignalChoice.Choices.find(c=>c.Next==='Done'&&c.Condition.includes("$mode.state.S='day-close'"));
 await behavioral('close-signal-removed','origin-guard',()=>{const m=fixture({mode:prod('day-close'),desired:0,spots:[SPOT],holder:SPOT});foreignLease(m,3600000);return m},terminate,d=>{d.States.SignalChoice.Choices=d.States.SignalChoice.Choices.filter(c=>c!==closeSignal(d))},async(r,m,mut)=>{assert.equal(r.status,mut?'FAIL':'PASS');assert.equal(m.trace.includes('BootstrapBusy'),mut)});
 await behavioral('close-signal-any-mode','origin-guard',standby('spot-active'),terminate,d=>swap(closeSignal(d),/\$mode\.state\.S='day-close' and /,''),async(r,m,mut)=>assert.equal(Boolean(m.store.get('instance#'+SPOT)?.terminatingAt),!mut));
}
// A-4 and A-3. Each part of the two new conditions, removed or made true alone, must change a real replay.
{
 const swap=(c,from,to)=>{assert.ok(from.test(c.Condition),String(from));c.Condition=c.Condition.replace(from,to)};
 const owns=d=>d.States.Reconcile.Choices.find(c=>c.Next==='PrepareOwnsOd');
 const deferred=async(r,m,mut)=>{assert.equal(m.trace.at(-1)==='PrepareOwnsOd',mut);assert.equal(proofRequested(m),!mut)};
 await behavioral('prepare-owns-od-removed','origin-guard',()=>bootingOd(),odRunningEvent(),d=>{d.States.Reconcile.Choices=d.States.Reconcile.Choices.filter(c=>c.Next!=='PrepareOwnsOd')},async(r,m,mut)=>deferred(r,m,!mut));
 await behavioral('prepare-owns-od-any-mode','origin-guard',()=>bootingOd({state:'failback'}),odRunningEvent(),d=>swap(owns(d),/^\{% \$mode\.state\.S='failover-prep'/,'{% true'),deferred);
 await behavioral('prepare-owns-od-no-window','origin-guard',()=>bootingOd({ago:QUIESCE}),odRunningEvent(),d=>swap(owns(d),/\$millis\(\)<\$number\(\$tickDay\.odStartedAt\.N\)\+4800000/,'true'),deferred);
 await behavioral('prepare-owns-od-ignores-proof','origin-guard',()=>bootingOd({ago:1500000,readyAt:fixed-1200000}),odRunningEvent(),d=>swap(owns(d),/\$not\(\$exists\(\$tickReady\.readyAt\.N\).*\) %\}$/s,'true %}'),deferred);
 await behavioral('od-holder-no-start-recovers','origin-guard',()=>{const m=bootingOd({readyAt:fixed-120000});m.store.delete('day#2026-10-21');return m},odRunningEvent(),d=>{d.States.Reconcile.Choices=d.States.Reconcile.Choices.filter(c=>!(c.Next==='ManualRecoveryRequired'&&c.Condition.includes("$holder='")))},async(r,m,mut)=>{assert.equal(r.error==='Runtime.ManualRecovery',!mut);assert.equal(m.store.get('mode').state.S,mut?'od-active':'failover-prep')});
 await behavioral('prepare-owns-od-any-proof','origin-guard',()=>bootingOd({readyAt:fixed-180000}),odRunningEvent(),d=>swap(owns(d),/>=\$number\(\$tickDay\.odStartedAt\.N\)/,'>=0'),async(r,m,mut)=>{assert.equal(m.trace.at(-1)==='PrepareOwnsOd',!mut);assert.equal(m.trace.includes('RecoverObserved'),mut)});
 const cleanup=d=>d.States.CleanupOdChoice.Choices[0];
 await behavioral('failback-cleanup','origin-guard',failbackChild,failbackInput(),d=>swap(cleanup(d),/ and \$not\(\$request\.intent='failback'\)/,''),async(r,m,mut)=>{assert.equal(r.status,'PASS');assert.equal(odStopRequested(m),mut)});
 // FailbackOwnsOd: a tick in the gap between the child's release and the parent's re-acquire, against the parent's real run.
 // Without the choice, or without the parent's failbackUntil, the tick starts a stop of the OD before the end-to-end smoke.
 const gapTick=async(guard,standby)=>{const p=failbackParent('ReadFailbackAddress',guard);await replay(standby,p.m,failbackParentInput(),3000,'parent');return p.tick};
 {const t=await gapTick(readDoc('origin-guard'),readDoc('od-standby'));assert.equal(t.last,'FailbackOwnsOd');assert.equal(t.stop,false);controls++}
 for(const [label,guard,standby] of [
  ['failback-owns-od-removed',(d=>{d.States.Reconcile.Choices=d.States.Reconcile.Choices.filter(c=>c.Next!=='FailbackOwnsOd');return d})(readDoc('origin-guard')),readDoc('od-standby')],
  ['failback-until-unrecorded',readDoc('origin-guard'),(d=>{const u=d.States.RecordFailback.Arguments.TransactItems.find(x=>x.Update?.UpdateExpression?.includes('failbacks')).Update;assert.ok(u.UpdateExpression.startsWith('SET failbackUntil = :until '));u.UpdateExpression=u.UpdateExpression.replace('SET failbackUntil = :until ','');delete u.ExpressionAttributeValues[':until'];return d})(readDoc('od-standby'))]]){
  const t=await gapTick(guard,standby);assert.equal(t.stop,true,label);assert.notEqual(t.last,'FailbackOwnsOd',label);killed++;byType['behavioral-'+label]=1}
 const ownsOd=d=>d.States.Reconcile.Choices.find(c=>c.Next==='FailbackOwnsOd');
 const tick=(until,state='spot-active',od='running')=>()=>{const m=failbackChild({until});m.store.get('mode').state.S=state;m.o.holder=SPOT;m.o.odState=od;return m};
 const owned=async(r,m,mut)=>assert.equal(m.trace.at(-1)==='FailbackOwnsOd',mut);
 const reconcileTick={trigger:'manual',scheduledTime:'manual-owns-tick',intent:'reconcile'};
 await behavioral('failback-owns-od-no-window','origin-guard',tick(fixed-1),reconcileTick,d=>swap(ownsOd(d),/\$millis\(\)<\$number\(\$tickDay\.failbackUntil\.N\)/,'true'),owned);
 await behavioral('failback-owns-od-any-mode','origin-guard',tick(fixed+1800000,'od-active'),reconcileTick,d=>swap(ownsOd(d),/^\{% \$mode\.state\.S='spot-active'/,'{% true'),owned);
 await behavioral('failback-owns-od-od-stopped','origin-guard',tick(fixed+1800000,'spot-active','stopped'),reconcileTick,d=>swap(ownsOd(d),/\$instances\[InstanceId='i-[0-9a-f]+'\]\[0\]\.State\.Name='running'/,'true'),owned);
 await behavioral('failback-owns-od-supervise-removed','od-standby',tick(fixed+1800000),{trigger:'manual',scheduledTime:'manual-owns-supervise',action:'supervise'},d=>{d.States.Supervision.Choices=d.States.Supervision.Choices.filter(c=>c.Next!=='FailbackOwnsOd')},async(r,m,mut)=>assert.equal(m.trace.at(-1)==='FailbackOwnsOd',!mut));
 await behavioral('failback-cleanup-all','origin-guard',failbackChild,{trigger:'manual',scheduledTime:'manual-promote-spot',intent:'promote-spot',target:SPOT},d=>swap(cleanup(d),/\$not\(\$request\.intent='failback'\)/,'false'),async(r,m,mut)=>{assert.equal(r.status,'PASS');assert.equal(odStopRequested(m),!mut)});
}
// 2026-12-08, the first real Spot interruption: each part of the fix, removed or widened alone, must change a replay of it.
{
 const pb=async(label,name,scenario,edit,safety)=>{const a=await scenario(readDoc(name));await safety(a,false);controls++;const doc=readDoc(name);edit(doc);const b=await scenario(doc);await safety(b,true);killed++;byType['interruption-'+label]=(byType['interruption-'+label]??0)+1};
 const swap=(c,from,to)=>{assert.ok(from.test(c.Condition),String(from));c.Condition=c.Condition.replace(from,to)};
 const inRun=(make,input)=>async doc=>{const m=make();const r=await replay(doc,m,input(m),1500);return {r,m}};
 // The EIP holder readers: the unguarded read ends the run where 12-08's ReadOdPromotion did.
 for(const[reader,c]of Object.entries(readers))await pb('address-unguarded',c.name,doc=>readerRun(reader,2,doc),d=>{const a=d.States[reader].Assign,k=Object.keys(a).find(k=>String(a[k]).includes('Addresses[0].InstanceId'));a[k]='{% $states.result.Addresses[0].InstanceId %}'},async({r,m},mut)=>assert.equal(c.done(r,m),!mut));
 // The cancellation retry: removed, widened to every error, or unbounded.
 const notice=(conflicts,extra)=>inRun(()=>guardNotice(conflicts,extra),m=>guardSignal(m,'EC2 Spot Instance Interruption Warning'));
 const fence=d=>d.States.FencePrepare.Retry[0],fenceCalls=m=>m.calls.filter(x=>x.state==='FencePrepare').length;
 await pb('txn-retry-removed','origin-guard',notice({FencePrepare:1}),d=>{delete d.States.FencePrepare.Retry},async({m},mut)=>assert.equal(preparesSent(m),mut?0:1));
 await pb('txn-retry-every-error','origin-guard',notice({},{failAt:'FencePrepare',error:'States.Timeout'}),d=>{fence(d).ErrorEquals=['States.ALL']},async({m},mut)=>assert.equal(fenceCalls(m),mut?3:1));
 await pb('txn-retry-task-failed','origin-guard',notice({},{failAt:'FencePrepare',error:'DynamoDb.InternalServerError'}),d=>{fence(d).ErrorEquals=['States.TaskFailed']},async({m},mut)=>assert.equal(fenceCalls(m),mut?3:1));
 await pb('txn-retry-unbounded','origin-guard',notice({FencePrepare:3}),d=>{fence(d).MaxAttempts=10},async({m},mut)=>assert.equal(preparesSent(m),mut?1:0));
 // A second prepare of a failover another prepare owns, before its Bootstrap (PrepareGate) and after it (PeerPrepareChoice).
 const gate=d=>d.States.PrepareGate.Choices.find(c=>c.Next==='PrepareOwnedByPeer'),lost=d=>d.States.PeerPrepareChoice.Choices[0];
 const peerEnded=async({m},mut)=>assert.equal(m.trace.includes('PrepareOwnedByPeer'),mut),peerReleased=async({m},mut)=>assert.equal(m.trace.includes('ReleasePeerPrepare'),mut);
 const forged=m=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-forged',source:'aws.evil','detail-type':'EC2 Spot Instance Interruption Warning',detail:{'instance-id':raceSpot}}});
 await pb('peer-no-window','od-standby',inRun(()=>peerFixture(fixed-QUIESCE-1),guardPrepare),d=>swap(gate(d),/ and \$millis\(\)<\$number\(\$day\.odStartedAt\.N\)\+4800000/,''),peerEnded);
 await pb('peer-no-start','od-standby',inRun(()=>{const m=peerFixture();m.store.delete('day#2026-10-21');return m},guardPrepare),d=>swap(gate(d),/ and \$exists\(\$day\.odStartedAt\.N\) and \$millis\(\)<\$number\(\$day\.odStartedAt\.N\)\+4800000/,''),peerEnded);
 await pb('peer-any-mode','od-standby',inRun(()=>{const m=peerFixture();m.store.get('mode').state.S='od-active';return m},guardPrepare),d=>swap(gate(d),/ and \$mode\.state\.S='failover-prep'/,''),peerEnded);
 await pb('peer-any-event','od-standby',inRun(()=>peerFixture(),forged),d=>swap(gate(d),/\$request\.trigger!='event' or /,'true or '),peerEnded);
 const after=(edit,extra={})=>inRun(()=>withHook(raceFixture([readyResult()],{},{holder:raceSpot,...extra}),async(s,x)=>{if(s==='FailoverMode'&&!x.attempt&&!x.moved){x.moved=true;edit(x)}}),guardPrepare);
 await pb('peer-after-any-mode','od-standby',after(x=>{preparing(x,x.now);x.store.get('mode').state.S='od-active'}),d=>swap(lost(d),/ and \$peerMode\.state\.S='failover-prep'/,''),peerReleased);
 await pb('peer-after-no-window','od-standby',after(x=>preparing(x,x.now-QUIESCE-1)),d=>swap(lost(d),/ and \$millis\(\)<\$number\(\$peerDay\.odStartedAt\.N\)\+4800000/,''),peerReleased);
 await pb('peer-after-any-approval','od-standby',after(x=>{preparing(x,x.now);x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'}),d=>swap(lost(d),/ and \$peerMode\.approvalRef\.S=\$mode\.approvalRef\.S/,''),peerReleased);
 await pb('peer-after-disarmed','od-standby',after(x=>{preparing(x,x.now);x.store.get('mode').enabled.BOOL=false}),d=>swap(lost(d),/ and \$peerMode\.enabled\.BOOL=true/,''),peerReleased);
 await pb('peer-catches-every-error','od-standby',after(x=>preparing(x,x.now),{failAt:'FailoverMode',error:'DynamoDb.InternalServerError'}),d=>{d.States.FailoverMode.Catch[0].ErrorEquals=['States.ALL']},peerEnded);
 await pb('peer-skips-release','od-standby',inRun(()=>lateDuplicate(),guardPrepare),d=>{lost(d).Next='PrepareOwnedByPeer'},async({m},mut)=>assert.equal(m.store.has('lock#runtime'),mut));
 // origin-guard while a prepare replaces an interrupted Spot holder.
 const owns=d=>d.States.Reconcile.Choices.find(c=>c.Next==='PrepareOwnsFailover'),ownsEnded=async({m},mut)=>assert.equal(m.trace.at(-1)==='PrepareOwnsFailover',mut);
 await pb('owns-failover-no-notice','origin-guard',inRun(()=>peerFixture(fixed-2000),odStateEvent),d=>swap(owns(d),/ and \(\$exists\(\$holderRecord\.interruptionAt\.N\) or \$exists\(\$holderRecord\.terminatingAt\.N\) or \(\$exists\(\$holderRecord\.healthFailures\.N\) and \$number\(\$holderRecord\.healthFailures\.N\)>=2\)\)/,''),ownsEnded);
 // #204: a guard-health prepare (no notice, the holder's second failed refresh). The count, removed, lowered or raised alone.
 const failing=(m,hf)=>{m.store.set('instance#'+raceSpot,{...(m.store.get('instance#'+raceSpot)??{}),pk:{S:'instance#'+raceSpot},healthFailures:{N:hf}});return m};
 const health=/\$number\(\$holderRecord\.healthFailures\.N\)>=2/,notOwned=async(x,mut)=>ownsEnded(x,!mut);
 await pb('owns-failover-no-health','origin-guard',inRun(()=>failing(peerFixture(fixed-2000),'2'),odStateEvent),d=>swap(owns(d),/ or \(\$exists\(\$holderRecord\.healthFailures\.N\) and \$number\(\$holderRecord\.healthFailures\.N\)>=2\)/,''),notOwned);
 await pb('owns-failover-health-one','origin-guard',inRun(()=>failing(peerFixture(fixed-2000),'1'),odStateEvent),d=>swap(owns(d),health,'$number($holderRecord.healthFailures.N)>=1'),ownsEnded);
 await pb('owns-failover-health-three','origin-guard',inRun(()=>failing(peerFixture(fixed-2000),'2'),odStateEvent),d=>swap(owns(d),health,'$number($holderRecord.healthFailures.N)>=3'),notOwned);
 // BootstrapOrphan comes first and takes every start past the window; the window keeps the choice right in any position.
 await pb('owns-failover-first-without-window','origin-guard',inRun(()=>interruptedSpot(peerFixture(fixed-QUIESCE)),odStateEvent),d=>{const c=owns(d);swap(c,/ and \$millis\(\)<\$number\(\$tickDay\.odStartedAt\.N\)\+4800000/,'');const cs=d.States.Reconcile.Choices;cs.splice(cs.indexOf(c),1);cs.unshift(c)},ownsEnded);
 // 2026-12-21 (N1): the od-standby event run records the holder's notice before it moves the mode. Each part, removed or
 // widened alone, must change a replay: a tick in the boot wait (lease free, valid ready, no rebalanceAt), the record's
 // kept value and field, and the refusal path it shares with FailoverMode.
 const lossChoice=d=>d.States.PathChoice.Choices.find(c=>c.Next==='RecordHolderLoss'),lossRecord=d=>d.States.RecordHolderLoss.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S.includes('instance#')).Update;
 const lossEvent=m=>guardSignal(m,'EC2 Spot Instance Interruption Warning'),holderRecord=m=>m.store.get('instance#'+raceSpot)??{};
 const holderTerminate=m=>({trigger:'event',scheduledTime:new Date(m.now).toISOString(),event:{id:'MOCK-terminate',source:'aws.autoscaling','detail-type':'EC2 Instance-terminate Lifecycle Action',detail:{AutoScalingGroupName:vars.asg_name,EC2InstanceId:raceSpot}}});
 const lossRun=(input=lossEvent,edit=()=>{})=>inRun(()=>{const m=raceFixture([notReady(),readyResult()],{PollBoot:async x=>{await replay(readDoc('origin-guard'),x,{trigger:'scheduler',scheduledTime:new Date(x.now).toISOString()},1500,'guard-tick')},ReadOdPromotion:async x=>{x.o.spotState='shutting-down';await guardPromote(x)}},{holder:raceSpot});edit(m);return m},input);
 await pb('holder-loss-unrecorded','od-standby',lossRun(),d=>{const cs=d.States.PathChoice.Choices;cs.splice(cs.indexOf(lossChoice(d)),1)},async({m},mut)=>assert.equal(m.store.get('mode').state.S,mut?'spot-active':'od-active'));
 await pb('holder-loss-any-prepare','od-standby',lossRun(()=>guardPrepare()),d=>{lossChoice(d).Condition="{% $path='prepare' %}"},async({m},mut)=>assert.equal(!!holderRecord(m).terminatingAt,mut));
 await pb('holder-loss-overwrites','od-standby',lossRun(lossEvent,m=>interruptedSpot(m,{at:fixed-25000})),d=>{lossRecord(d).UpdateExpression='SET #signal = :now'},async({m},mut)=>assert.equal(holderRecord(m).interruptionAt.N===String(fixed-25000),!mut));
 await pb('holder-loss-one-field','od-standby',lossRun(holderTerminate),d=>{lossRecord(d).ExpressionAttributeNames['#signal']='interruptionAt'},async({m},mut)=>assert.equal(!!holderRecord(m).interruptionAt,mut));
 const duplicate=(extra={})=>inRun(()=>withHook(raceFixture([readyResult()],{},{holder:raceSpot,...extra}),async(s,x)=>{if(s==='Bootstrap'&&!x.attempt&&!x.moved){x.moved=true;preparing(x,x.now);interruptedSpot(x,{at:x.now-100})}}),lossEvent);
 await pb('holder-loss-refusal-fails','od-standby',duplicate(),d=>{d.States.RecordHolderLoss.Catch[0].Next='Failure'},async({m},mut)=>assert.equal(m.trace.includes('PrepareOwnedByPeer'),!mut));
 await pb('holder-loss-catches-every-error','od-standby',duplicate({failAt:'RecordHolderLoss',error:'DynamoDb.InternalServerError'}),d=>{d.States.RecordHolderLoss.Catch[0].ErrorEquals=['States.ALL']},peerEnded);
 // A refresh failing after the holder's notice.
 const leaving=d=>d.States.HealthFailureChoice.Choices.find(c=>c.Next==='ReleaseHolderLeaving'),leavingEnded=async({m},mut)=>assert.equal(m.trace.at(-1)==='HolderLeaving',mut);
 await pb('holder-leaving-stale','od-standby',inRun(()=>failingRefresh({at:fixed-600000}),guardHealth),d=>swap(leaving(d),/ and \$millis\(\)-\$number\(\$healthRecord\.interruptionAt\.N\)<600000/,''),leavingEnded);
 await pb('holder-leaving-any','od-standby',inRun(()=>failingRefresh(null),guardHealth),d=>{leaving(d).Condition='{% true %}'},leavingEnded);
 await pb('holder-leaving-before-second-failure','od-standby',inRun(()=>failingRefresh({at:fixed-60000,healthFailures:1}),guardHealth),d=>{const cs=d.States.HealthFailureChoice.Choices,c=leaving(d);cs.splice(cs.indexOf(c),1);cs.unshift(c)},async({m},mut)=>assert.equal(preparesSent(m),mut?0:1));
 await pb('holder-leaving-skips-release','od-standby',inRun(()=>failingRefresh({at:fixed-9000}),guardHealth),d=>{leaving(d).Next='HolderLeaving'},async({m},mut)=>assert.equal(m.store.has('lock#runtime'),mut));
}
// 2026-12-09 P0 and P1 (eipRetryAdoptTests in runtime-asl.test.mjs). Each mutant edits the generated definitions and must
// break the one property its replay names; the unmutated control keeps it. run returns true when the property is broken.
{
 const od=vars.od_instance_id,dayKey='day#2026-10-21';
 const PREPARE_WINDOW_TEXT="($mode.scope.S='rehearsal' or ($number($fromMillis($millis(),'[F1]','+0900'))<=5 and $fromMillis($millis(),'[H01]:[m01]','+0900')>='07:00' and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:40'))";
 const calls=(m,state)=>m.calls.filter(x=>x.state===state).length,mode=m=>m.store.get('mode').state.S,day=m=>m.store.get(dayKey);
 const swap=(st,from,to)=>{const c=st.Choices?st.Choices:[st];let hit=0;for(const x of c){const key=x.Condition!==undefined?'Condition':'ConditionExpression';if(x[key].includes(from)){x[key]=x[key].split(from).join(to);hit++}}assert.ok(hit>0,'mutant text present: '+from)};
 const reconcileAdopt=d=>d.States.Reconcile.Choices.find(c=>c.Next==='ReadAdoptReady');
 const dayUpdate=d=>d.States.AdoptMode.Arguments.TransactItems.find(x=>x.Update?.Key.pk.S==='{% $dayKey %}').Update;
 const readyCheck=d=>d.States.AdoptMode.Arguments.TransactItems.find(x=>x.ConditionCheck?.Key.pk.S==='ready#'+od).ConditionCheck;
 const dropValue=(op,...keys)=>{for(const k of keys){assert.ok(!new RegExp(k+'(?![A-Za-z0-9_])').test(op.ConditionExpression+' '+(op.UpdateExpression??'')),k);delete op.ExpressionAttributeValues[k]}};
 async function p0p1(label,run,edit){
  assert.equal(await run({guard:readDoc('origin-guard'),standby:readDoc('od-standby')}),false,label+': the control keeps the property');controls++;
  const docs={guard:readDoc('origin-guard'),standby:readDoc('od-standby')};edit(docs);assert.equal(await run(docs),true,label+': the mutant breaks it');killed++;byType['p0p1-'+label]=1;
 }
 const promote=async(guard,m)=>{await replay(guard,m,promoteOdInput(),4000);return m};
 const stale=`The networkInterface ID '${SPOT_ENI}' does not exist`;
 const retried=(failure,setup)=>async({guard})=>{const m=promoteOdChild({failures:[failure]});setup?.(m);await promote(guard,m);return calls(m,'Associate')>1};
 const failbackRetried=(eni)=>async({guard})=>{const m=failbackChild();m.o.failures={Associate:[staleEniError(eni)]};m.o.midHook=async(s,x)=>{if(s==='ReReadTarget'){x.o.holder='';x.o.staleEni=eni}};await replay(guard,m,failbackInput(),2000);return calls(m,'Associate')>1};
 const classify=d=>d.States.ClassifyAssociateError;
 // P0: what the classification refuses.
 await p0p1('cause-regex-relaxed',retried({error:'Ec2.Ec2Exception',cause:ec2Cause(stale,500)}),({guard})=>{const c=classify(guard).Choices[0],before=c.Condition;c.Condition=c.Condition.replace(/\$contains\(\$associateCause, \/\^The networkInterface ID.*?\)\?\$\/\)/,()=>'$contains($associateCause, /does not exist/)');assert.notEqual(c.Condition,before)});
 await p0p1('cause-eni-not-the-address',retried(staleEniError('eni-0123456789abcdef0')),({guard})=>swap(classify(guard),'$addresses[0].NetworkInterfaceId = $eni','true'));
 await p0p1('cause-eni-of-the-target',failbackRetried(SPOT_ENI),({guard})=>swap(classify(guard),'$not($eni in $instances[InstanceId=$target].NetworkInterfaces.NetworkInterfaceId)','true'));
 await p0p1('cause-eni-of-od',failbackRetried(vars.od_eni_id),({guard})=>swap(classify(guard),`$eni != '${vars.od_eni_id}'`,'true'));
 await p0p1('holder-still-running',retried(staleEniError(SPOT_ENI),m=>{m.o.midHook=undefined;m.o.spotState='running'}),({guard})=>swap(classify(guard),"($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])",'true'));
 await p0p1('classify-default-retries',retried(accessDeniedError()),({guard})=>{classify(guard).Default='AssociateFailure'});
 const exhausted=async({guard})=>{const m=promoteOdChild({failures:Array.from({length:20},()=>staleEniError(SPOT_ENI))});await promote(guard,m);return calls(m,'Associate')!==8};
 await p0p1('retry-limit-raised',exhausted,({guard})=>swap(guard.States.RetryAssociate,'$attempts<8','$attempts<9'));
 await p0p1('retry-limit-removed',exhausted,({guard})=>swap(guard.States.RetryAssociate,'$attempts<8','true'));
 await p0p1('association-needed-skipped',async({guard})=>{const m=promoteOdChild({failures:[staleEniError(SPOT_ENI,{applied:true})]});await promote(guard,m);return calls(m,'Associate')!==1},({guard})=>{guard.States.StableTarget.Choices[0].Next='FenceAssociate'});
 const replay1209=async({guard})=>{const m=promoteOdChild({failures:[staleEniError(SPOT_ENI)]});await promote(guard,m);return mode(m)!=='od-active'};
 await p0p1('ec2exception-uncaught',replay1209,({guard})=>{guard.States.Associate.Catch.splice(1,1)});
 await p0p1('catch-assign-dropped',replay1209,({guard})=>{delete guard.States.Associate.Catch[1].Assign});
 await p0p1('retry-skips-snapshot',async({guard})=>{const m=promoteOdChild({failures:[staleEniError(SPOT_ENI,{applied:true})]});await promote(guard,m);return calls(m,'Associate')!==1},({guard})=>{guard.States.WaitRetryAssociate.Next='FenceAssociate'});
 // #141 A: a healthy Spot promoted to an unheld address in place of the prepare. Each mutant must either move the address
 // where the control does not, or lose the prepare the control still asks for.
 {
  const OTHER='i-0000000000000000b';
  const unheldTick=async(guard,edit)=>{const m=await unheldSpotSpentStarts();edit?.(m);const from=m.writes.length,c0=m.calls.length;await replay(guard,m,{trigger:'manual',scheduledTime:'manual-141-mutation',intent:'reconcile'},2000);return {m,from,c0}};
  const moved=x=>x.m.calls.slice(x.c0).some(c=>c.state==='Associate');
  const lostPrepare=x=>!x.m.writes.slice(x.from).some(w=>w.operation==='startExecution'&&JSON.parse(w.args.Input).action==='prepare');
  const unheldChoice=d=>d.States.Reconcile.Choices.find(c=>c.Next==='UnheldSpot');
  const healthy="$group.Instances[LifecycleState='InService' and HealthStatus='Healthy']";
  await p0p1('unheld-two-spots',async({guard})=>moved(await unheldTick(guard,m=>{m.o.spots=[SPOT,OTHER];m.o.desired=2})),({guard})=>swap(unheldChoice(guard),`$count(${healthy})=1 and `,''));
  await p0p1('unheld-window',async({guard})=>moved(await unheldTick(guard,m=>{m.now=Date.parse('2026-10-21T12:40:00.000Z');m.store.get('ready#'+SPOT).validUntil.N=String(m.now+600000);m.o.spotLaunchAt=m.now-1800000})),({guard})=>swap(unheldChoice(guard),' and '+PREPARE_WINDOW_TEXT,''));
  await p0p1('unheld-mode',async({guard})=>moved(await unheldTick(guard,m=>{m.store.get('mode').state.S='od-active'})),({guard})=>swap(unheldChoice(guard),"$mode.state.S in ['spot-active','degraded']","true"));
  await p0p1('unheld-running',async({guard})=>lostPrepare(await unheldTick(guard,m=>{m.o.spotState='stopping'})),({guard})=>swap(unheldChoice(guard),`$instances[InstanceId=${healthy}[0].InstanceId][0].State.Name='running'`,'true'));
  await p0p1('unheld-profile',async({guard})=>lostPrepare(await unheldTick(guard,m=>{m.o.badSpotProfile=true})),({guard})=>swap(unheldChoice(guard),`$instances[InstanceId=${healthy}[0].InstanceId][0].IamInstanceProfile.Arn='${vars.spot_instance_profile_arn}'`,'true'));
  await p0p1('unheld-fallback',async({guard})=>lostPrepare(await unheldTick(guard,m=>m.store.delete('ready#'+SPOT))),({guard})=>{guard.States.UnheldSpotPolicy.Default='RecoverUnheld'});
  await p0p1('unheld-policy-drift',async({guard})=>lostPrepare(await unheldTick(guard,m=>{m.store.get('ready#'+SPOT).validUntil.N=String(m.now-1)})),({guard})=>swap(guard.States.UnheldSpotPolicy,'$number($ready.validUntil.N)>$millis()','true'));
  await p0p1('unheld-stable-guard',async({guard})=>moved(await unheldTick(guard,m=>{m.o.midHook=async(st,x)=>{if(st==='ReReadTarget')x.o.holder=vars.od_instance_id}})),({guard})=>{const c=guard.States.StablePromotionPolicy.Choices,i=c.findIndex(x=>x.Condition.includes('unheld-spot'));assert.ok(i>0);c.splice(i,1)});
  await p0p1('unheld-stable-guard-target',async({guard})=>moved(await unheldTick(guard,m=>{m.o.midHook=async(st,x)=>{if(st==='ReReadTarget'){x.o.spots=[SPOT,OTHER];x.o.desired=2;x.o.holder=OTHER}}})),({guard})=>swap(guard.States.StablePromotionPolicy.Choices.find(x=>x.Condition.includes('unheld-spot')),"$not($holder in ['', $target])","$not($holder in ['', $target, '"+OTHER+"'])"));
 }

 // P1: the adoption.
 const adopted=m=>day(m)?.adopts?.N==='1';
 const adoptsWith=make=>async({guard,standby})=>{const m=make();await adoptRun(m,{tickDoc:guard,childDoc:standby});return adopted(m)};
 const bothChoices=(from,to)=>({guard,standby})=>{swap(guard.States.AdoptChoice,from,to);swap(standby.States.AdoptChoice,from,to)};
 await p0p1('proof-before-start',adoptsWith(()=>unheldOd({odLaunchAt:fixed-700000,ready:{readyAt:{N:String(fixed-660001)}}})),d=>{swap(d.guard.States.AdoptChoice,'$number($adoptReady.readyAt.N)>=$number($tickDay.odStartedAt.N)','true');swap(d.standby.States.AdoptChoice,'$number($adoptReady.readyAt.N)>=$number($day.odStartedAt.N)','true');const c=readyCheck(d.standby);c.ConditionExpression=c.ConditionExpression.replace(' AND readyAt >= :observed','');dropValue(c,':observed')});
 await p0p1('proof-before-launch',adoptsWith(()=>unheldOd({odLaunchAt:fixed-400000})),bothChoices(`$number($adoptReady.readyAt.N)>=$toMillis($instances[InstanceId='${od}'][0].LaunchTime)`,'true'));
 await p0p1('proof-of-another-image',adoptsWith(()=>unheldOd({ready:{sha:{S:'b'.repeat(40)}}})),d=>{bothChoices('$adoptReady.sha.S=$liveSha','true')(d);const c=readyCheck(d.standby);c.ConditionExpression=c.ConditionExpression.replace(' AND sha = :sha','');dropValue(c,':sha')});
 await p0p1('adopt-cap-removed',async({guard,standby})=>{const m=unheldOd({invocations:{OdReadinessRead:[hostFailure()]}});await adoptRun(m,{tickDoc:guard,childDoc:standby});m.now+=1800000;const n=m.writes.length;await adoptRun(m,{tickDoc:guard,childDoc:standby,promote:false});return !!adoptRequested(m,n)},
  ({guard,standby})=>{swap(reconcileAdopt(guard),'($not($exists($tickDay.adopts.N)) or $number($tickDay.adopts.N)<1)','true');swap(standby.States.AdoptGate,'($not($exists($day.adopts.N)) or $number($day.adopts.N)<1)','true');const u=dayUpdate(standby);u.ConditionExpression=u.ConditionExpression.replace('(attribute_not_exists(adopts) OR adopts < :max) AND ','');dropValue(u,':max')});
 const gateRead=edit=>async({guard,standby})=>{const m=unheldOd();await replay(guard,m,{trigger:'manual',scheduledTime:'manual-mutant-tick',intent:'reconcile'},1500,'tick');const input=JSON.parse(adoptRequested(m).args.Input);m.o.midHook=async(s,x)=>{if(s==='Bootstrap')edit(x)};await replay(standby,m,input,1500);return day(m).adoptedAt!==undefined};
 await p0p1('adopt-count-not-in-transaction',gateRead(x=>{x.store.get(dayKey).adopts={N:'1'}}),({standby})=>{const u=dayUpdate(standby);u.ConditionExpression=u.ConditionExpression.replace('(attribute_not_exists(adopts) OR adopts < :max) AND ','');dropValue(u,':max')});
 await p0p1('adopt-start-not-bound',gateRead(x=>{x.store.get(dayKey).odStartedAt={N:String(x.now)}}),({standby})=>{const u=dayUpdate(standby);u.ConditionExpression=u.ConditionExpression.replace(' AND odStartedAt = :observed','');dropValue(u,':observed')});
 const sends=(m,checkMode)=>m.writes.filter(x=>x.operation==='sendCommand'&&x.args.Parameters.checkMode[0]===checkMode).length;
 await p0p1('adopt-starts-od',async({guard,standby})=>{const m=unheldOd();await adoptRun(m,{tickDoc:guard,childDoc:standby});return m.writes.some(x=>x.operation==='startInstances')},({standby})=>{standby.States.AdoptMode.Next='FenceStartOd'});
 await p0p1('adopt-skips-readiness',async({guard,standby})=>{const m=unheldOd();await adoptRun(m,{tickDoc:guard,childDoc:standby});return sends(m,'local')===0},({standby})=>{standby.States.AdoptMode.Next='AttestOd'});
 await p0p1('adopt-any-time',async({guard,standby})=>{const m=unheldOdAt('2026-10-24T03:00:00.000Z');const n=m.writes.length;await adoptRun(m,{tickDoc:guard,childDoc:standby});return !!adoptRequested(m,n)},({guard})=>swap(reconcileAdopt(guard),PREPARE_WINDOW_TEXT,'true'));
 await p0p1('adopt-no-deadline-margin',adoptsWith(()=>unheldOd({day:{odDeadline:{N:String(fixed+1199999)}}})),({guard,standby})=>{swap(reconcileAdopt(guard),'$number($tickDay.odDeadline.N)-$millis()>=1200000','true');swap(standby.States.AdoptGate,'$number($day.odDeadline.N)-$millis()>=1200000','true');const u=dayUpdate(standby);u.ConditionExpression=u.ConditionExpression.replace(' AND odDeadline >= :minDeadline','');dropValue(u,':minDeadline')});
 await p0p1('adopt-ignores-hold',adoptsWith(()=>unheldOd({hold:true})),({standby})=>{swap(standby.States.AdoptGate,' and $hold=false','');const tx=standby.States.AdoptMode.Arguments.TransactItems;tx.splice(tx.findIndex(x=>x.ConditionCheck?.Key.pk.S==='standby-hold'),1)});
 await p0p1('adopt-failure-not-owned',async({guard,standby})=>{const m=unheldOd({invocations:{OdReadinessRead:[hostFailure()]}});await adoptRun(m,{tickDoc:guard,childDoc:standby});return mode(m)!=='degraded'},({standby})=>{standby.States.AdoptMode.Assign.ownsMode=false});
 await p0p1('adopt-request-reaches-refresh',async({standby})=>{const m=unheldOd();m.store.get('mode').state.S='od-active';m.o.holder=od;delete m.o.staleEni;await replay(standby,m,{trigger:'manual',scheduledTime:'manual-stale-adopt',action:'supervise',reason:'unheld-od-adopt'},1500);return m.writes.length>0},({standby})=>{standby.States.Supervision.Choices.shift()});
 await p0p1('unproved-od-left-running',async({guard,standby})=>{const m=unheldOd();m.store.delete('ready#'+od);const {from}=await adoptRun(m,{tickDoc:guard,childDoc:standby});return !odStopRequested(m,from)},({guard})=>{guard.States.AdoptChoice.Default='Done'});
 await p0p1('orphan-start-only',async({guard})=>{const m=unheldOd({day:{odStartedAt:{N:String(fixed-18000000)},adoptedAt:{N:String(fixed-600000)},adopts:{N:'1'}}});m.store.get('mode').state.S='failover-prep';await replay(guard,m,reconcile(m,'mutant-orphan'),1500,'guard');return mode(m)==='degraded'},
  ({guard})=>{for(const[st,d]of[[guard.States.Reconcile.Choices[0],'$tickDay'],[guard.States.OrphanRecheck.Choices[0],'$orphanDay']])swap(st,`$max([$number(${d}.odStartedAt.N), $exists(${d}.adoptedAt.N) ? $number(${d}.adoptedAt.N) : 0])`,`$number(${d}.odStartedAt.N)`)});
 // starts<3: no failback once the day's starts are spent.
 await p0p1('failback-after-starts-spent',async({standby})=>{const m=failbackReady(3);await replay(standby,m,failbackParentInput(),2000);return m.trace.includes('SelectFailback')},({standby})=>swap(standby.States.Supervision.Choices.find(c=>c.Next==='SelectFailback'),' and ($not($exists($day.starts.N)) or $number($day.starts.N)<3)',''));
}
// 2026-12-10 (#152, the refresh-superseded tests in runtime-asl.test.mjs). Each guard of the path that only the path has,
// removed or widened alone, must let a refresh that has to fail end refresh-superseded; the unmutated control keeps it failed.
// The arming, approval, maintenance, lease, writeUntil and redrive checks of SupersededChoice are repeated by the fenced
// release, which refuses them on its own, so removing one of them alone still ends Failed and is not a mutant here.
{
 const od=vars.od_instance_id;
 const pb=async(label,make,edit,broken)=>{const run=async doc=>{const m=make();const r=await replay(doc,m,guardHealth(),1500);return {r,m}};
  assert.equal(broken(await run(readDoc('od-standby'))),false,label+': the control keeps the property');controls++;
  const doc=readDoc('od-standby');edit(doc.States);assert.equal(broken(await run(doc)),true,label+': the mutant breaks it');killed++;byType['superseded-'+label]=1};
 const ends=({r,m})=>r.status==='PASS'&&m.trace.at(-1)==='RefreshSuperseded';
 const swap=(st,from,to)=>{const c=st.Choices[0];assert.ok(c.Condition.includes(from),'mutant text present: '+from);c.Condition=c.Condition.split(from).join(to)};
 const late=()=>supersededRefresh(undefined,undefined,'RefreshSpotSmoke');
 const scripted=(reasons,site='RecordHealthFailure')=>()=>{const m=site==='RecordHealthFailure'?late():supersededRefresh();m.o.failures={[site]:[0,1,2].map(()=>({error:'DynamoDb.TransactionCanceledException',cause:cancelCause(reasons)}))};return m};
 const sig=f=>`($exists($supersedeRecord.${f}.N) and $number($supersedeRecord.${f}.N)<=$millis() and $millis()-$number($supersedeRecord.${f}.N)<600000)`;
 const moved=(state,holder)=>()=>supersededRefresh(undefined,x=>{x.store.get('mode').state.S='failover-prep';x.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odStartedAt:{N:String(x.now)},odDeadline:{N:String(x.now+7200000)},starts:{N:'1'}});if(state)x.store.get('mode').state.S=state;if(holder!==undefined)x.o.holder=holder});
 await pb('classify-any-cancellation',scripted(['None','TransactionConflict','None','None']),s=>{s.ClassifyRefreshConflict.Choices[0].Condition='{% true %}'},ends);
 await pb('classify-any-reasons',scripted(['ConditionalCheckFailed','ConditionalCheckFailed','None','None']),s=>swap(s.ClassifyRefreshConflict,'\\[None, ConditionalCheckFailed, None, None\\]','\\[[A-Za-z, ]+\\]'),ends);
 // P3-c9: the same classification at the fence of the smoke, whose transaction has three items.
 await pb('fence-classify-any-cancellation',scripted(['None','TransactionConflict','None'],'FenceRefreshSpotSmoke'),s=>{s.ClassifyRefreshFence.Choices[0].Condition='{% true %}'},ends);
 await pb('fence-classify-any-reasons',scripted(['ConditionalCheckFailed','ConditionalCheckFailed','None'],'FenceRefreshSpotSmoke'),s=>swap(s.ClassifyRefreshFence,'\\[None, ConditionalCheckFailed, None\\]','\\[[A-Za-z, ]+\\]'),ends);
 await pb('fence-unclassified',()=>supersededRefresh(),s=>{s.FenceRefreshSpotSmoke.Catch=[{ErrorEquals:['States.ALL'],Next:'Failure'}]},x=>!ends(x));
 await pb('mode-degraded',moved('degraded'),s=>swap(s.SupersededChoice,"$supersedeMode.state.S in ['failover-prep','od-active']","$supersedeMode.state.S in ['failover-prep','od-active','degraded']"),ends);
 await pb('no-notice',()=>{const m=supersededRefresh(null);m.store.get('instance#'+raceSpot).asg={S:vars.asg_name};return m},s=>swap(s.SupersededChoice,`(${sig('interruptionAt')} or ${sig('terminatingAt')})`,'true'),ends);
 await pb('notice-stale',()=>supersededRefresh({at:Date.parse('2026-10-21T09:00:00.000Z')-600000}),s=>swap(s.SupersededChoice,'$millis()-$number($supersedeRecord.interruptionAt.N)<600000','true'),ends);
 await pb('notice-future',()=>supersededRefresh({at:Date.parse('2026-10-21T09:00:00.000Z')+60000}),s=>swap(s.SupersededChoice,'$number($supersedeRecord.interruptionAt.N)<=$millis()','true'),ends);
 await pb('record-any-group',()=>{const m=supersededRefresh();m.store.get('instance#'+raceSpot).asg.S='ec-portfolio-demo-other';return m},s=>swap(s.SupersededChoice,"$supersedeRecord.asg.S='"+vars.asg_name+"' and ",''),ends);
 await pb('holder-any',moved(undefined,'i-0000000000000000f'),s=>swap(s.SupersededChoice,"$supersedeHolder in [$target,'"+od+"']",'true'),ends);
 await pb('holder-unassociated',moved(undefined,''),s=>swap(s.SupersededChoice,"$supersedeHolder in [$target,'"+od+"']","$supersedeHolder in [$target,'"+od+"','']"),ends);
 await pb('skips-release',()=>supersededRefresh(),s=>{s.SupersededChoice.Choices[0].Next='RefreshSuperseded'},({m})=>m.store.has('lock#runtime'));
 await pb('records-the-failure',late,s=>{s.SupersededChoice.Choices[0].Next='RecordHealthFailure';s.RecordHealthFailure.Arguments.TransactItems[1]=s.ReleaseRefreshSuperseded.Arguments.TransactItems[1]},({m})=>m.store.get('instance#'+raceSpot).healthFailures.N!=='0');
 await pb('no-retry',late,s=>{delete s.RecordHealthFailure.Retry},({m})=>m.calls.filter(x=>x.state==='RecordHealthFailure').length!==3);
}
// #154: each new condition of the launch loop breaker, mutated in the generated ASL, changes a replayed outcome.
{
 const day=m=>m.store.get(LAUNCH_DAY)??{},num=(m,k)=>Number(day(m)[k]?.N);
 async function lm(label,run,edit,bad){const a=launchDocs();assert.equal(await bad(await run(a)),false,label+' control');controls++;
  const b=launchDocs();edit(b);assert.equal(await bad(await run(b)),true,label+' mutant');killed++;byType['launch-'+label]=1}
 const cut=(text,part,to)=>{assert.ok(text.includes(part),part);return text.split(part).join(to)};
 const tally=(part,to)=>d=>{const a=d.guard.States.LaunchTally.Assign;a.launchTally=cut(a.launchTally,part,to)};
 const when=(next,part,to='true')=>d=>{const c=d.standby.States.Supervision.Choices.find(x=>x.Next===next);c.Condition=cut(c.Condition,part,to)};
 const dayUpdate=(d,state)=>d.standby.States[state].Arguments.TransactItems.map(x=>x.Update).find(x=>x?.Key.pk.S==='{% $dayKey %}');
 const resetWithout=part=>d=>{const u=dayUpdate(d,'ResetCooldown');u.UpdateExpression=cut(u.UpdateExpression,part,'')};
 const grace=(over={})=>async d=>{const m=graceFixture({inServiceFor:1200000,...over});if(over.record&&'firstInServiceAt' in over.record)delete m.store.get('instance#'+SPOT).firstInServiceAt;await superviseNow(m,d.standby);return m};
 const kept=m=>m.o.desired===1&&!m.trace.includes('CooldownPath');
 // The tally (origin-guard LaunchTally).
 await lm('success-resets',d=>noon1210(d),tally('[$>$since]',''),r=>r.recorded.launchFailures.N!=='0');
 await lm('failure-keeps-since',d=>failuresOnly(d,{ticks:['12:30:05']}),tally("$failed ? $n($d.launchFailuresSince) : $max([$n($d.launchFailuresSince), $t])","$max([$n($d.launchFailuresSince), $t])"),r=>!scaledIn(r.ticks['12:30:05']));
 await lm('since-is-latest-success',async d=>{const m=odActiveAt(jst('12:08:00'));await launchRun(m,jst('12:09:03'),true,{doc:d.guard,processedAt:jst('12:09:05')});await launchRun(m,jst('12:09:01'),true,{doc:d.guard,processedAt:jst('12:09:06')});await launchRun(m,jst('12:09:02'),false,{doc:d.guard,processedAt:jst('12:09:07')});return m},
  tally("$max([$n($d.launchFailuresSince), $t])","$t"),m=>day(m).launchFailures.N!=='0');
 await lm('window-drops-failures',async d=>{const m=odActiveAt(jst('13:20:00'),{day:{launchWindowStart:{N:String(jst('12:08:40'))},launchCount:{N:'9'},abandonCount:{N:'0'},launchFailures:{N:'2'},launchFailureTimes:{S:jst('12:09:00')+','+jst('12:10:00')}}});await launchRun(m,jst('13:20:00'),false,{doc:d.guard});return m},
  tally("$current ? $append([], $split($d.launchFailureTimes.S, ',')[$!=''].$number($)) : []","$append([], $split($d.launchFailureTimes.S, ',')[$!=''].$number($))"),m=>day(m).launchFailures.N!=='1');
 await lm('event-time-cap',async d=>{const m=odActiveAt(jst('12:08:00'));await launchRun(m,jst('12:09:30'),false,{doc:d.guard,processedAt:jst('12:09:00')});return m},tally('$min([$toMillis($request.scheduledTime), $now])','$toMillis($request.scheduledTime)'),m=>num(m,'lastLaunchEventAt')!==jst('12:09:00'));
 await lm('newest-ten',async d=>{const m=odActiveAt(jst('12:08:00'));for(let i=0;i<12;i++)await launchRun(m,jst('12:09:00')+i*10000,false,{doc:d.guard});return m},tally('$count($times)>10 ? $times[[$count($times)-10..$count($times)-1]] : $times','$times'),m=>day(m).launchFailures.N!=='10');
 await lm('last-failure-only-on-failure',async d=>{const m=odActiveAt(jst('12:08:00'));for(const t of ['12:08:39','12:09:25'])await launchRun(m,jst(t),false,{doc:d.guard,abandon:true});m.o.spots=[SPOT];await launchRun(m,jst('12:12:00'),true,{doc:d.guard});return m},
  tally("$failed ? $max([$n($d.lastLaunchFailureAt), $t]) : $n($d.lastLaunchFailureAt)","$max([$n($d.lastLaunchFailureAt), $t])"),m=>num(m,'lastLaunchFailureAt')!==jst('12:09:25'));
 // A: the cooldown conditions (od-standby Supervision -> CooldownPath).
 await lm('cooldown-on-failures',d=>failuresOnly(d,{ticks:['12:30:05']}),when('CooldownPath','($exists($day.launchFailures.N) and $number($day.launchFailures.N)>=3)','false'),r=>!scaledIn(r.ticks['12:30:05']));
 await lm('cooldown-on-abandon',d=>failuresOnly(d,{times:['12:08:39','12:09:25'],ticks:['12:30:05'],abandon:true}),when('CooldownPath','($exists($day.abandonCount.N) and $number($day.abandonCount.N)>=2)','false'),r=>!scaledIn(r.ticks['12:30:05']));
 await lm('cooldown-on-churn',d=>churn(d),when('CooldownPath','($exists($day.launchSuccesses.N) and $number($day.launchSuccesses.N)>=3)','false'),r=>!scaledIn(r.tick));
 // B: the readiness grace. Its odDeadline clause is not mutated: BootstrapStop is evaluated first and stops OD at the deadline.
 await lm('grace',grace({inServiceFor:2999999}),when('CooldownPath','$millis()-$since<3000000','false'),m=>!kept(m));
 await lm('grace-length',grace({inServiceFor:3000000}),when('CooldownPath','<3000000','<6000000'),m=>kept(m));
 await lm('grace-candidate-read',grace({inServiceFor:2999999}),d=>{const k=d.standby.States.ReadCandidateRecord.Arguments.Key.pk;k.S="{% 'instance#none' %}"},m=>!kept(m));
 for(const[label,over,part]of [
  ['starts',{starts:3},'($not($exists($day.starts.N)) or $number($day.starts.N)<3)'],['failbacks',{failbacks:2},'($not($exists($day.failbacks.N)) or $number($day.failbacks.N)<2)'],
  ['ban',{day:{failbackBanUntil:{N:String(fixed+1)}}},'($not($exists($day.failbackBanUntil.N)) or $number($day.failbackBanUntil.N)<=$millis())'],
  ['interruption',{record:{interruptionAt:{N:String(fixed-60000)}}},'$not($exists($candidateRecord.interruptionAt))'],['terminating',{record:{terminatingAt:{N:String(fixed-60000)}}},'$not($exists($candidateRecord.terminatingAt))'],
  ['rebalance',{record:{rebalanceAt:{N:String(fixed-1800000)}}},'($not($exists($candidateRecord.rebalanceAt.N)) or $millis()-$number($candidateRecord.rebalanceAt.N)>1800000)'],
  ['hold',{hold:true},'$hold=false'],['21:00',{now:jst('21:00:00')},"$fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00'"],
  ['spot-profile',{badSpotProfile:true},"$i.IamInstanceProfile.Arn='"+vars.spot_instance_profile_arn+"'"]])
  await lm('grace-'+label,grace(over),when('CooldownPath',part),m=>!m.trace.includes('CooldownPath'));
 // C: no resume when a failback is impossible (Supervision -> ResumePath).
 for(const[label,opts,part]of [['starts',{starts:3},'($not($exists($day.starts.N)) or $number($day.starts.N)<3)'],['failbacks',{failbacks:2},'($not($exists($day.failbacks.N)) or $number($day.failbacks.N)<2)'],
  ['ban',{day:{failbackBanUntil:{N:String(jst('15:00:00'))}}},'($not($exists($day.failbackBanUntil.N)) or $number($day.failbackBanUntil.N)<=$millis())']])
  await lm('resume-'+label,d=>failuresOnly(d,{ticks:['12:30:05','13:30:05','14:30:05'],...opts}),when('ResumePath',part),r=>Object.values(r.ticks).some(resumedSpot));
 // D3: 60 minutes after the last real failure, not after the recording run.
 await lm('d3',d=>failuresOnly(d,{ticks:['12:30:05','13:30:05'],stepMs:200}),d=>{dayUpdate(d,'RecordCooldown').ExpressionAttributeValues[':until']={N:'{% $string($millis()+3600000) %}'}},r=>!resumedSpot(r.ticks['13:30:05']));
 // ResetCooldown clears what the new conditions read.
 // #184: which failures are mailed, what the pause says, and that a mail comes after the released lease.
 const choice=(part,to)=>d=>{const c=d.guard.States.LaunchNoticeChoice.Choices[0];c.Condition=cut(c.Condition,part,to)};
 const mails=(...events)=>async d=>{const m=odActiveAt(jst('12:08:00')),out=[];for(const[t,ok=false,message=NO_CAPACITY[0],processedAt]of events){m.o.spots=ok?[SPOT]:[];out.push(mailed(await mailRun(m,jst(t),ok,{doc:d.guard,message,processedAt:processedAt&&jst(processedAt)}))?.cause??'-')}return{m,out:out.join()}};
 const quota='You have requested more vCPU capacity than your current vCPU limit of 32 allows. Launching EC2 instance failed.';
 await lm('mail-first-only',mails(['12:08:39'],['12:09:39']),choice('$launchTally.failures=1','true'),x=>x.out!=='capacity,-');
 await lm('mail-late-failure',mails(['12:10:00',true],['12:11:00'],['12:09:30',false,NO_CAPACITY[0],'12:11:05']),choice(' and $toMillis($request.scheduledTime)>$launchTally.since',''),x=>x.out!=='-,capacity,-');
 await lm('mail-other-cause',mails(['12:08:39'],['12:09:39',false,quota]),choice('$not($contains(','false and $not($contains('),x=>x.out!=='capacity,other');
 await lm('mail-capacity-words',mails(['12:08:39'],['12:09:39',false,quota]),choice('/no spot capacity available|do not have sufficient .* capacity/','/capacity/'),x=>x.out!=='capacity,other');
 await lm('mail-both-capacity-messages',mails(['12:08:39'],['12:09:39',false,NO_CAPACITY[1]]),choice('|do not have sufficient .* capacity',''),x=>x.out!=='capacity,-');
 await lm('mail-no-success',mails(['12:08:39',true]),choice('$event."detail-type"=\'EC2 Instance Launch Unsuccessful\' and ',''),x=>x.out!=='-');
 await lm('mail-after-release',mails(['12:08:39']),d=>{d.guard.States.RecordLaunchDay.Next='LaunchNoticeChoice'},x=>x.m.store.has('lock#runtime'));
 for(const[state,next]of [['CoolSpot','SpotCooldownStarted'],['ResetCooldown','SpotResumed']])await lm('mail-after-release-'+state,async d=>{const{m}=await cooledDown(d);await superviseNow(m,d.standby,'x-'+state);m.now=jst('13:30:05');await superviseNow(m,d.standby,'y-'+state);return m},d=>{d.standby.States[state].Next=next},m=>m.store.has('lock#runtime'));
 const pause=(part,to)=>d=>{const o=d.standby.States.SpotCooldownStarted.Output;o.notice=cut(o.notice,part,to)},gives=(expected,opts)=>[d=>cooledDown(d,opts),x=>mailed(x.r)?.notice.includes('No tick is expected')!==expected];
 for(const[label,opts,part,to]of [['starts',{day:{starts:{N:'3'}}},'$number($coolDay.starts.N)<3','true'],['failbacks',{day:{failbacks:{N:'2'}}},'$number($coolDay.failbacks.N)<2','true'],['ban',{day:{failbackBanUntil:{N:String(jst('13:10:14'))}}},'$number($coolDay.failbackBanUntil.N)<=$until','true']]){const[run,bad]=gives(true,opts);await lm('mail-no-resume-'+label,run,pause(part,to),bad)}
 {const[run,bad]=gives(false,{day:{failbackBanUntil:{N:String(jst('13:10:13'))}}});await lm('mail-resume-after-ban',run,pause('<=$until','<=$millis()'),bad)}
 {const late={times:['19:28:00','19:29:00','19:30:00'],tick:'19:30:05',odStartedAt:jst('19:00:00'),day:{odDeadline:{N:String(jst('22:00:00'))}}},[run,bad]=gives(true,late);await lm('mail-last-tick',run,pause("<'20:30'","<'21:00'"),bad)}
 const resume=({day:extra={},late}={})=>async d=>{const m=odActiveAt(fixed,{desired:0,day:{cooldownUntil:{N:String(fixed-1)},launchWindowStart:{N:String(fixed-1000)},launchFailures:{N:'5'},launchFailureTimes:{S:'1,2,3,4,5'},launchSuccesses:{N:'3'},...extra}});
  await superviseNow(m,d.standby,'resume');if(late){await launchRun(m,fixed-30000,false,{doc:d.guard,processedAt:fixed+10000});return m}m.now=fixed+1800000;await superviseNow(m,d.standby,'after-resume');return m};
 await lm('reset-failures',resume(),resetWithout('launchFailures=:zero, '),m=>m.o.desired===0);
 await lm('reset-successes',resume({day:{launchFailures:{N:'0'}}}),resetWithout(', launchSuccesses=:zero'),m=>m.o.desired===0);
 await lm('reset-since',resume({late:true}),resetWithout('launchFailuresSince=:now, '),m=>day(m).launchFailures.N!=='0');
 // R1/R2: the grace of a Spot no tick has observed yet, and the same condition again on reads under the lease.
 const since='$exists($candidateRecord.firstInServiceAt.N) ? $number($candidateRecord.firstInServiceAt.N) : $toMillis($i.LaunchTime)';
 const unseen=launchedFor=>async d=>{const m=unobserved(launchedFor);await superviseNow(m,d.standby);return m};
 const recheck=(part,to)=>d=>{const c=d.standby.States.CooldownRecheck.Choices[0];c.Condition=cut(c.Condition,part,to)};
 const cooled=m=>m.trace.includes('CooldownPath');
 await lm('unobserved-grace',unseen(1200000),when('CooldownPath',since,'$number($candidateRecord.firstInServiceAt.N)'),cooled);
 await lm('unobserved-no-record',unseen(1200000),when('CooldownPath',' or $not($exists($candidateRecord.pk))',''),cooled);
 await lm('unobserved-bound',unseen(3000000),when('CooldownPath','$toMillis($i.LaunchTime)','$millis()'),m=>!cooled(m));
 await lm('observed-first',grace({inServiceFor:2999999}),when('CooldownPath',since,'$toMillis($i.LaunchTime)'),m=>!kept(m));
 await lm('r1',async d=>{const m=await racing(d);return racingTick(m,d,{between:x=>{x.o.spotNeverReady=false}})},when('CooldownPath',since,'$number($candidateRecord.firstInServiceAt.N)'),x=>x.trace.includes('CooldownPath'));
 await lm('recheck',d=>raceWhile('tallied',d),d=>{d.standby.States.CooldownRecheck.Choices[0].Condition='{% true %}'},scaledIn);
 await lm('recheck-day',d=>raceWhile('tallied-interrupted',d),recheck('$coolDay','$day'),scaledIn);
 await lm('recheck-group',d=>raceWhile('in-service',d),d=>{recheck('$coolGroup','$group')(d);recheck('$coolInstances','$instances')(d)},scaledIn);
 await lm('recheck-record',d=>raceWhile('interrupted',d),recheck('$coolRecord','$candidateRecord'),x=>!scaledIn(x));
 await lm('recheck-record-key',d=>raceWhile('interrupted',d),d=>{d.standby.States.ReadCooldownRecord.Arguments.Key.pk.S="{% 'instance#none' %}"},x=>!scaledIn(x));
 await lm('recheck-hold',d=>raceWhile('hold',d),recheck('$coolHold','$hold'),x=>!scaledIn(x));
 await lm('recheck-mode',d=>raceWhile('degraded',d),recheck('$coolMode','$mode'),x=>x.s.status!=='PASS');
 await lm('cooldown-end-lease-day',d=>raceWhile('fourth-failure',d),d=>{const u=dayUpdate(d,'RecordCooldown').ExpressionAttributeValues[':until'];u.N=cut(u.N,'$coolDay','$day')},x=>num(x.m,'cooldownUntil')!==jst('12:30:09')+3600000);
 await lm('superseded-releases',d=>raceWhile('tallied',d),d=>{d.standby.States.ReleaseCooldownSuperseded={Type:'Pass',Next:'CooldownSuperseded'}},x=>x.m.store.has('lock#runtime'));
 await lm('superseded-succeeds',d=>raceWhile('tallied',d),d=>{d.standby.States.CooldownRecheck.Default='Failure'},x=>x.s.status!=='PASS');
 await lm('candidate-read-fails-closed',async d=>{const m=unobserved(1200000);m.o.failAt='ReadCandidateRecord';return superviseNow(m,d.standby)},d=>{d.standby.States.ReadCandidateRecord.Catch[0].Next='ActionChoice'},r=>r.status==='PASS');
 await lm('cooldown-read-fails-closed',async d=>{const m=await racing(d);m.o.failAt='ReadCooldownRecord';return racingTick(m,d)},d=>{d.standby.States.ReadCooldownRecord.Catch[0].Next='ReleaseCooldownSuperseded'},x=>x.s.status==='PASS');
}
// #124: each clause of the WaitStable skip, the confirmation under the lease, and the retry it allows, against the fixture
// that clause alone refuses. The control keeps the wait (or the refusal); the mutant changes it.
{
 const OD=vars.od_instance_id,promoteOd={trigger:'manual',scheduledTime:'manual-MOCK-PromoteOd',intent:'promote-od'};
 const skip=['StableSkipChoice','StableSkipConfirm'],skips=m=>m.trace.includes('SkipStable')&&!m.trace.includes('WaitStable');
 const cutBoth=(part,to='true')=>d=>{for(const n of skip){const c=d.States[n].Choices.find(x=>x.Next!=='StablePromotionPolicy');assert.ok(c.Condition.includes(part),n+' '+part);c.Condition=c.Condition.replace(part,to)}};
 const record=edit=>()=>{const m=doomedHolder();edit(m);return m};
 const sk=(label,factory,edit,input=promoteOd)=>behavioral('stable-skip-'+label,'origin-guard',factory,input,edit,async(r,m,mut)=>assert.equal(skips(m),mut,label+' '+m.trace.slice(-4).join(',')));
 const signal=/ and \(\$signalAt:=[^;]*;[^]*?<600000\)/;
 await sk('signal',record(m=>{delete m.store.get('instance#'+SPOT).interruptionAt}),d=>{for(const n of skip){const c=d.States[n].Choices.find(x=>x.Next!=='StablePromotionPolicy');assert.ok(signal.test(c.Condition));c.Condition=c.Condition.replace(signal,'')}});
 await sk('window',record(m=>{m.store.get('instance#'+SPOT).interruptionAt.N=String(fixed-600000)}),cutBoth(' and $millis()-$signalAt<600000',''));
 await sk('not-yet',record(m=>{m.store.get('instance#'+SPOT).interruptionAt.N=String(fixed+1000)}),cutBoth(' and $signalAt<=$millis()',''));
 await sk('service-desired',record(m=>{m.o.service.desired=1}),cutBoth('$service.DesiredCount=0'));
 await sk('service-running',record(m=>{m.o.service.running=1}),cutBoth('$service.RunningCount=0'));
 await sk('service-pending',record(m=>{m.o.service.pending=1}),cutBoth('$service.PendingCount=0'));
 await sk('proof-of-this-start',record(m=>{m.store.get('ready#'+OD).readyAt.N=String(fixed-90000)}),cutBoth('$number($ready.readyAt.N)>=$number($tickDay.odStartedAt.N)'));
 await sk('mode',record(m=>{m.store.get('mode').state.S='degraded'}),cutBoth("$mode.state.S='failover-prep'"));
 await sk('holder-running',record(m=>{m.o.spotState='shutting-down'}),cutBoth("$instances[InstanceId=$holder][0].State.Name='running'"));
 await sk('holder-profile',record(m=>{m.o.badSpotProfile=true}),cutBoth("$instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}'".replace('${spot_instance_profile_arn}',vars.spot_instance_profile_arn)));
 await sk('intent',()=>doomedHolder({spotEndsAfterMs:null}),cutBoth("$request.intent='promote-od'"),{trigger:'manual',scheduledTime:'manual-MOCK-RestoreRequest',intent:'restore-od'});
 // Under the lease: a decision the first snapshot no longer supports keeps the wait.
 await sk('confirm',()=>doomedHolder({at:{ReReadTarget:x=>{x.o.service={desired:1,running:0,pending:1}}}}),d=>{d.States.StableSkipConfirm.Default='StableSkipConfirmed'});
 // Once: a P0 retry after a confirmed skip re-reads with the holder gone and must not fall back into the wait.
 const race=()=>doomedHolder({spotEndsAfterMs:null,at:{Associate:(x,end)=>end(x)}});
 await behavioral('stable-skip-confirm-once','origin-guard',race,promoteOd,d=>{d.States.StableSkipConfirm.Choices.shift()},async(r,m,mut)=>assert.equal(m.trace.includes('WaitStable'),mut));
 // The retry it allows: without the clause, a Spot ending between the confirmed snapshot and Associate degrades the mode.
 await behavioral('stable-skip-retry','origin-guard',race,promoteOd,d=>{const c=d.States.ClassifyAssociateError.Choices[0],part=/ or \(\$stableSkip = 'confirmed'[^]*?terminatingAt\.N\)\)\)/;assert.ok(part.test(c.Condition));c.Condition=c.Condition.replace(part,'')},async(r,m,mut)=>assert.equal(r.status,mut?'FAIL':'PASS'));
 // And it stays tied to the skip: with the wait kept, the same race is still refused.
 const raceNoSkip=()=>doomedHolder({spotEndsAfterMs:null,service:{desired:1,running:1,pending:0},at:{Associate:(x,end)=>end(x)}});
 await behavioral('stable-skip-retry-only-after-skip','origin-guard',raceNoSkip,promoteOd,d=>{const c=d.States.ClassifyAssociateError.Choices[0];assert.ok(c.Condition.includes("$stableSkip = 'confirmed'"));c.Condition=c.Condition.replace("$stableSkip = 'confirmed'","true")},async(r,m,mut)=>assert.equal(r.status,mut?'PASS':'FAIL'));
}
// P3-c9. Each part of the operator prepare (F2) and of the refresh fences (F1), removed or widened alone, must change the replay
// it is there for. run returns true when the property is broken; the unmutated control keeps it.
{
 const OD=vars.od_instance_id,TIME=new Date(fixed).toISOString(),standby=()=>readDoc('od-standby');
 const pm=async(label,run,edit)=>{assert.equal(await run(standby()),false,label+': the control keeps the property');controls++;const d=standby();edit(d.States);assert.equal(await run(d),true,label+': the mutant breaks it');killed++;byType['operator-prepare-'+label]=1};
 // The stop branch of ActionChoice has the same clauses since #220; these mutants are the prepare's.
 const cut=(st,from,to='true')=>{const c=st.Choices.find(x=>x.Next!=='BootstrapStop'&&x.Condition.includes(from));assert.ok(c,'mutant text present: '+from);assert.equal(c.Condition.split(from).length,2,'once: '+from);c.Condition=c.Condition.replace(from,()=>to)};
 // The input, before the lease: every one of these must end in BadInput. The Spot's ready# is valid.
 const accepted=(input,holder)=>async doc=>{const m=plannedSpot(-300000,holder===undefined?{}:{holder});const r=await replay(doc,m,input,3000,'operator');return r.error!=='BadInput'};
 const op=(over={},drop=[])=>{const x={...operatorPrepare(raceSpot),...over};for(const k of drop)delete x[k];return x};
 const automatic="($request.trigger='manual' and $request.action='prepare' and $not($exists($request.expectedHolder)) and ",operator="($request.trigger='manual' and $request.action='prepare' and $count($keys($request))=4 and ";
 await pm('input-any-prepare',accepted(op({reason:'rehearsal-failover'})),s=>{const c=s.ActionChoice.Choices.find(x=>x.Next==='PrepareGate');c.Condition="{% $not($exists($request.action)) or $request.action='prepare' %}"});
 for(const[state,reason]of[['Prepare','guard-signal'],['RequestHealthFailover','health-failed-twice'],['OpenMissed','open-missed']])
  await pm('input-start-'+reason,accepted(op({reason},['expectedHolder'])),s=>cut(s.ActionChoice," and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-"+state+'$/)',''));
 await pm('input-automatic-reason',accepted({...guardPrepareAt('MOCK'),reason:'other'}),s=>cut(s.ActionChoice,"$request.reason='guard-signal'"));
 await pm('input-automatic-holder',accepted({...guardPrepareAt('MOCK'),expectedHolder:raceSpot}),s=>cut(s.ActionChoice,automatic,"($request.trigger='manual' and $request.action='prepare' and "));
 await pm('input-automatic-action',accepted((({action,...x})=>x)(guardPrepareAt('MOCK'))),s=>cut(s.ActionChoice,automatic,"($request.trigger='manual' and $not($exists($request.expectedHolder)) and "));
 await pm('input-operator-trigger',accepted(op({trigger:'scheduler',scheduledTime:TIME})),s=>cut(s.ActionChoice,operator,"($request.action='prepare' and $count($keys($request))=4 and "));
 await pm('input-operator-action',accepted(op({target:raceSpot},['action'])),s=>cut(s.ActionChoice,operator,"($request.trigger='manual' and $count($keys($request))=4 and "));
 await pm('input-operator-fields',accepted(op({reason:'rehearsal-failover'})),s=>cut(s.ActionChoice,operator,"($request.trigger='manual' and $request.action='prepare' and "));
 await pm('input-operator-holder',accepted(op({expectedHolder:'none'})),s=>cut(s.ActionChoice,"$request.expectedHolder=($holder='' ? 'none' : $holder)"));
 await pm('input-operator-empty',accepted(op({expectedHolder:''}),''),s=>cut(s.ActionChoice,"($holder='' ? 'none' : $holder)",'$holder'));
 // Under the lease: the mode must not move.
 const moved=make=>async doc=>{const m=make();const before=protectedState(m);await replay(doc,m,operatorPrepare(raceSpot),3000,'operator');return protectedState(m)!==(m.before??before)};
 const at=(state,m,edit)=>withHook(m,async(s,x)=>{if(s===state&&(state==='PlannedFailoverMode'||!x.edited)){x.edited=true;edit(x,x.store.get('ready#'+raceSpot)??{});x.before=protectedState(x)}});
 const proof=s=>s.PlannedFailoverMode.Arguments.TransactItems.find(x=>x.ConditionCheck?.Key.pk.S.includes('ready#')).ConditionCheck;
 const without=(part,...values)=>s=>{const c=proof(s);assert.ok(c.ConditionExpression.includes(part));c.ConditionExpression=c.ConditionExpression.replace(part,'').replace(/^ AND | AND $/,'');for(const v of values)delete c.ExpressionAttributeValues[v]};
 await pm('not-planned',moved(()=>plannedSpot(-300000)),s=>{const cs=s.PathChoice.Choices;cs.splice(cs.findIndex(c=>c.Next==='ReadPlannedHolder'),1)});
 await pm('proof-unchecked',moved(()=>plannedSpot(-300000)),s=>{const t=s.PlannedFailoverMode.Arguments.TransactItems;t.splice(t.findIndex(x=>x.ConditionCheck?.Key.pk.S.includes('ready#')),1)});
 await pm('proof-any-time',moved(()=>plannedSpot(-300000)),without('validUntil < :now',':now'));
 await pm('proof-any-instance',moved(()=>at('PlannedFailoverMode',plannedSpot(),(x,r)=>{r.instanceId={S:'i-0000000000000000f'}})),without('instanceId = :expected',':expected'));
 await pm('proof-this-millisecond',moved(()=>at('PlannedFailoverMode',plannedSpot(),(x,r)=>{r.validUntil={N:String(x.now)}})),s=>{const c=proof(s);c.ConditionExpression=c.ConditionExpression.replace('validUntil < :now','validUntil <= :now')});
 await pm('proof-absent-passes',moved(()=>at('PlannedFailoverMode',plannedSpot(),x=>x.store.delete('ready#'+raceSpot))),s=>{const c=proof(s);c.ConditionExpression='attribute_not_exists(pk) OR ('+c.ConditionExpression+')'});
 await pm('holder-not-read-again',moved(()=>at('Bootstrap',plannedSpot(),x=>{x.o.holder='i-0000000000000000f'})),s=>{s.PlannedHolderChoice.Choices[0].Condition='{% true %}'});
 // The state shares the peer path and the ownership of FailoverMode.
 await pm('peer-path',async doc=>{const m=at('PlannedFailoverMode',plannedSpot(),x=>preparing(x,x.now));await replay(doc,m,operatorPrepare(raceSpot),3000,'operator');return m.trace.at(-1)!=='PrepareOwnedByPeer'},s=>{s.PlannedFailoverMode.Catch=[{ErrorEquals:['States.ALL'],Next:'Failure'}]});
 await pm('ownership',async doc=>{const m=plannedSpot(61000,{failAt:'SetDesiredSha'});await replay(doc,m,operatorPrepare(raceSpot),3000,'operator');return m.store.get('mode').state.S!=='degraded'},s=>{s.PlannedFailoverMode.Assign={ownsMode:false}});
 // F1: a refresh that read spot-active and takes the lease after a prepare moved the mode.
 const every=(s,...states)=>{for(const n of states){const mode=s[n].Arguments.TransactItems.find(x=>x.ConditionCheck?.Key.pk.S==='mode').ConditionCheck;assert.ok(mode.ConditionExpression.includes('#state IN (:s0)'));mode.ConditionExpression=mode.ConditionExpression.replace('#state IN (:s0)','#state IN (:s0, :s1)');mode.ExpressionAttributeValues[':s1']={S:'failover-prep'}}};
 const operator9=()=>operatorPrepare(raceSpot);
 await pm('refresh-smoke-any-mode',async doc=>{const{m}=await refreshRace(doc,operator9);return sent(m,'RefreshSpotSmoke')>0},s=>every(s,'FenceRefreshSpotSmoke'));
 await pm('refresh-proof-any-mode',async doc=>{const m=raceFixture([readyResult()],{},{holder:raceSpot});m.store.get('ready#'+raceSpot).validUntil={N:String(m.now-61000)};withHook(m,async(s,x)=>{if(s==='RefreshSpotAttest'&&!x.moved){x.moved=true;preparing(x,x.now)}});await replay(doc,m,guardHealth(),1500,'refresh');return Number(m.store.get('ready#'+raceSpot).validUntil.N)>m.now},s=>every(s,'RefreshSpotAttest'));
 await pm('refresh-race',async doc=>{const{m}=await refreshRace(doc,operator9);return m.store.get('mode').state.S!=='od-active'},s=>every(s,'FenceRefreshSpotSmoke','RefreshSpotAttest'));
}
// P3-c8. Each part of the reset at a Spot attestation (#205), of the second mode read of PrepareGate (#214) and of the wait for a
// database upgrade (#213), removed or widened alone, must change the replay it is there for. run returns true when the property
// is broken; the unmutated control keeps it.
{
 const pm=async(label,name,run,edit)=>{assert.equal(await run(readDoc(name)),false,label+': the control keeps the property');controls++;const d=readDoc(name);edit(d.States);assert.equal(await run(d),true,label+': the mutant breaks it');killed++;byType['p3c8-'+label]=1};
 const cut=(c,from,to='true')=>{assert.equal(c.Condition.split(from).length,2,'once: '+from);c.Condition=c.Condition.replace(from,()=>to)};
 // #205: with 1 left from before, the next single failure must ask for no prepare.
 for(const[state,c]of Object.entries(spotAttestations)){
  const items=s=>s[state].Arguments.TransactItems,reset=s=>items(s).findIndex(x=>x.Update?.Key.pk.S.includes("'instance#'"));
  const askedAfterOne=async doc=>{const{r,m}=await attestRun(state,1,{doc});assert.equal(r.status,'PASS');return (await failOnce(m,'one')).prepares>0};
  await pm('reset-removed-'+state,c.name,askedAfterOne,s=>{items(s).splice(reset(s),1)});
  await pm('reset-to-one-'+state,c.name,askedAfterOne,s=>{items(s)[reset(s)].Update.ExpressionAttributeValues[':none'].N='1'});
  await pm('reset-other-record-'+state,c.name,askedAfterOne,s=>{items(s)[reset(s)].Update.Key.pk.S="{% 'instance#none' %}"});
 }
 // #214.
 const standby=async(doc,m,input=guardPrepare())=>{const r=await replay(doc,m,input,1500,'duplicate');return {r,m,peer:r.status==='PASS'&&m.trace.at(-1)==='PrepareOwnedByPeer'}};
 const last=s=>s.PrepareGate.Choices.at(-1),decide=s=>s.GatePeerChoice.Choices[0],WINDOW=' and $millis()<$number($day.odStartedAt.N)+4800000';
 for(const[label,input]of Object.entries(duplicatePrepares))await pm('gate-reread-removed-'+label.split(' ').at(-1),'od-standby',async doc=>{const m=lateDay();return !(await standby(doc,m,input(m))).peer},s=>{s.PrepareGate.Choices.pop()});
 await pm('gate-decides-on-first-read','od-standby',async doc=>!(await standby(doc,lateDay())).peer,s=>{decide(s).Condition=decide(s).Condition.replaceAll('$gateMode','$mode')});
 const hidden=make=>async doc=>(await standby(doc,make())).peer;
 await pm('gate-hides-a-spent-day','od-standby',hidden(()=>spentDay()),s=>cut(decide(s),"$gateMode.state.S='failover-prep'"));
 await pm('gate-default-succeeds','od-standby',hidden(()=>spentDay()),s=>{s.GatePeerChoice.Default='PrepareOwnedByPeer'});
 for(const state of ['degraded','od-active','failback','day-close'])await pm('gate-peer-in-'+state,'od-standby',hidden(()=>lateDay({edit:x=>{x.store.get('mode').state.S=state}})),s=>cut(decide(s),"$gateMode.state.S='failover-prep'","$gateMode.state.S in ['failover-prep','"+state+"']"));
 await pm('gate-window','od-standby',hidden(()=>lateDay({startedAt:x=>x.now-QUIESCE})),s=>{cut(last(s),WINDOW,'');cut(decide(s),WINDOW,'')});
 await pm('gate-window-reads','od-standby',async doc=>(await standby(doc,spentDay({ago:QUIESCE}))).m.trace.includes('ReadGateMode'),s=>cut(last(s),WINDOW,''));
 await pm('gate-disarmed','od-standby',hidden(()=>lateDay({edit:x=>{x.store.get('mode').enabled.BOOL=false}})),s=>cut(decide(s),'$gateMode.enabled.BOOL=true'));
 await pm('gate-approval','od-standby',hidden(()=>lateDay({edit:x=>{x.store.get('mode').approvalRef.S='ANOTHER-APPROVAL'}})),s=>cut(decide(s),'$gateMode.approvalRef.S=$mode.approvalRef.S'));
 await pm('gate-scope','od-standby',hidden(()=>lateDay({edit:x=>{x.store.get('mode').scope.S='rehearsal'}})),s=>cut(decide(s),'$gateMode.scope.S=$mode.scope.S'));
 await pm('gate-armed-until','od-standby',hidden(()=>lateDay({extra:{mode:md()},edit:x=>{x.store.get('mode').armedUntil.S=new Date(fixed+3000000).toISOString()}})),s=>cut(decide(s),"($mode.scope.S='production' or $gateMode.armedUntil.S=$mode.armedUntil.S)"));
 await pm('gate-read-fails-open','od-standby',hidden(()=>lateDay({extra:{failAt:'ReadGateMode'}})),s=>{s.ReadGateMode.Catch[0].Next='PrepareOwnedByPeer'});
 await pm('gate-starts-a-prepare','od-standby',async doc=>(await standby(doc,lateDay())).m.writes.length>0,s=>{decide(s).Next='PreparePath'});
 await pm('gate-forged-event','od-standby',async doc=>{const m=lateDay();return (await standby(doc,m,{trigger:'event',scheduledTime:new Date(fixed).toISOString(),event:{id:'MOCK-forged',source:'aws.evil','detail-type':'EC2 Spot Instance Interruption Warning',detail:{'instance-id':raceSpot}}})).peer},
  s=>{for(const c of [last(s),decide(s)]){const at=c.Condition.indexOf("($request.trigger!='event' or "),end=c.Condition.indexOf(at<0?'':c===last(s)?' and $mode.state.S in':" and $gateMode.state.S=");assert.ok(at>0&&end>at);c.Condition=c.Condition.slice(0,at)+'true'+c.Condition.slice(end)}});
}
// #220. Each part of an operator's stop, removed or widened alone: the On-Demand host must not stop. And each part of the automatic
// form, broken alone, must change what origin-guard's own stop does.
{
 const OD=vars.od_instance_id,standby=()=>readDoc('od-standby');
 const pm=async(label,run,edit)=>{assert.equal(await run(standby()),false,label+': the control keeps the property');controls++;const d=standby();edit(d.States);assert.equal(await run(d),true,label+': the mutant breaks it');killed++;byType['operator-stop-'+label]=1};
 const cut=(c,from,to='true')=>{assert.equal(c.Condition.split(from).length,2,'once: '+from);c.Condition=c.Condition.replace(from,()=>to)};
 const input=s=>s.ActionChoice.Choices.find(x=>x.Next==='BootstrapStop'),path=(s,next)=>s.PathChoice.Choices.find(x=>x.Next===next),planned=s=>s.PlannedHolderChoice.Choices.find(x=>x.Next==='FenceStopOd');
 const stops=(input,holder=raceSpot,edit,state='degraded')=>async doc=>{const m=runningOd(state,holder);if(edit)withHook(m,async(s,x)=>{if(s==='Bootstrap')edit(x)});await replay(doc,m,input,1500,'stop');return m.writes.some(x=>x.operation==='stopInstances')};
 const op=(over={},drop=[])=>{const x={...operatorStop(raceSpot),...over};for(const k of drop)delete x[k];return x};
 const automatic="($request.trigger='manual' and $request.action='stop' and $not($exists($request.expectedHolder)) and ",operator="($request.trigger='manual' and $request.action='stop' and $count($keys($request))=4 and ";
 await pm('input-any-stop',stops(op({},['expectedHolder']),OD),s=>{input(s).Condition="{% $request.action='stop' %}"});
 for(const[state,reason]of[['StopStray','guard-signal'],['StopPreparedOd','spot-recovered']]){
  await pm('input-start-'+reason,stops(op({reason},['expectedHolder']),OD),s=>cut(input(s)," and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-"+state+'$/)',''));
  await pm('automatic-kept-'+reason,async doc=>!await stops(guardStopAt('MOCK',reason),OD)(doc),s=>cut(input(s),"$request.reason='"+reason+"'","$request.reason='other'"));
 }
 await pm('input-automatic-reason',stops({...guardStopAt('MOCK'),reason:'other'},OD),s=>cut(input(s),"$request.reason='guard-signal'"));
 await pm('input-automatic-holder',stops({...guardStopAt('MOCK'),expectedHolder:raceSpot}),s=>cut(input(s),automatic,"($request.trigger='manual' and $request.action='stop' and "));
 await pm('input-operator-trigger',stops(op({trigger:'scheduler',scheduledTime:new Date(fixed).toISOString()})),s=>cut(input(s),operator,"($request.action='stop' and $count($keys($request))=4 and "));
 await pm('input-operator-fields',stops(op({reason:'operator'})),s=>cut(input(s),operator,"($request.trigger='manual' and $request.action='stop' and "));
 await pm('input-operator-serving-host',stops(op({expectedHolder:OD}),OD),s=>cut(input(s)," and $request.expectedHolder!='"+OD+"'",''));
 await pm('input-operator-empty',async doc=>(await replay(doc,runningOd('degraded',''),op({expectedHolder:''}),1500,'stop')).error!=='BadInput',s=>cut(input(s),"($holder='' ? 'none' : $holder)",'$holder'));
 await pm('input-operator-holder',async doc=>(await replay(doc,runningOd('degraded',raceSpot),op({expectedHolder:'none'}),1500,'stop')).error!=='BadInput',s=>cut(input(s),"$request.expectedHolder=($holder='' ? 'none' : $holder)"));
 // Under the lease: the address moved to the On-Demand host after the input was checked.
 const taken=x=>{x.o.holder=OD};
 await pm('not-read-again',stops(op(),raceSpot,taken),s=>cut(s.StopModeChoice.Choices[0],' and $not($exists($request.expectedHolder))',''));
 await pm('holder-not-compared',stops(op(),raceSpot,taken),s=>{planned(s).Condition="{% $path='stop' %}"});
 await pm('refusal-stops',stops(op(),raceSpot,taken),s=>{s.PlannedHolderChoice.Default='FenceStopOd'});
 await pm('read-fails-open',async doc=>{const m=runningOd('degraded',raceSpot,{failAt:'ReadPlannedHolder'});await replay(doc,m,op(),1500,'stop');return m.writes.some(x=>x.operation==='stopInstances')},s=>{s.ReadPlannedHolder.Catch[0].Next='FenceStopOd'});
 await pm('no-holder',async doc=>!await stops(op({expectedHolder:'none'}),'')(doc),s=>cut(planned(s),"($plannedHolder='' ? 'none' : $plannedHolder)",'$plannedHolder'));
 // A stop never moves the mode, and a prepare never stops the host.
 await pm('stop-prepares',async doc=>{const m=runningOd('degraded');await replay(doc,m,op(),1500,'stop');return m.trace.includes('FailoverMode')},s=>{s.PathChoice.Choices=s.PathChoice.Choices.filter(x=>x.Next!=='ReadStopMode')});
 await pm('stop-moves-mode',async doc=>{const m=runningOd('degraded');m.store.get('ready#'+raceSpot).validUntil={N:String(m.now-61000)};await replay(doc,m,op(),1500,'stop');return m.trace.includes('PlannedFailoverMode')},s=>cut(s.PlannedHolderChoice.Choices[0],"$path='prepare' and ",''));
 await pm('prepare-stops',async doc=>{const m=plannedSpot();await replay(doc,m,operatorPrepare(raceSpot),3000,'operator');return m.trace.includes('FenceStopOd')},s=>{const c=planned(s);cut(c,"$path='stop' and ",'');s.PlannedHolderChoice.Choices.reverse()});

 // #222. The mode is read again under the lease: a requested stop leaves the host alone while a failover or a failback uses it.
 const pm2=(label,...rest)=>pm('mode-'+label,...rest),auto=guardStopAt('MOCK'),stopMode=s=>s.StopModeChoice.Choices;
 const ends=(input,state)=>async doc=>{const m=runningOd(state);const r=await replay(doc,m,input,1500,'stop');return {r,m}};
 await pm2('not-read',stops(auto,raceSpot,null,'failover-prep'),s=>{path(s,'FenceStopOd').Condition="{% $path='stop' %}"});
 for(const state of ['failover-prep','od-active','failback'])for(const[who,input]of[['automatic',auto],['operator',op()]]){
  await pm2(who+'-in-'+state,stops(input,raceSpot,null,state),s=>cut(stopMode(s)[who==='automatic'?0:1],"['off',","['off','"+state+"',"));
  if(who==='automatic')await pm2('alert-in-'+state,async doc=>(await ends(auto,state)(doc)).r.status==='FAIL',s=>cut(stopMode(s)[2],"'"+state+"'","'none'"));
 }
 for(const state of ['off','spot-active','day-close','degraded'])for(const[who,input]of[['automatic',auto],['operator',op()]])
  await pm2(who+'-kept-in-'+state,async doc=>!await stops(input,raceSpot,null,state)(doc),s=>cut(stopMode(s)[who==='automatic'?0:1],"'"+state+"'","'none'"));
 await pm2('first-read',stops(auto,raceSpot,x=>{x.store.get('mode').state.S='failover-prep'}),s=>{for(const c of stopMode(s))c.Condition=c.Condition.replace('$stopMode.','$mode.')});
 await pm2('read-fails-open',async doc=>{const m=runningOd('degraded',raceSpot,{failAt:'ReadStopMode'});await replay(doc,m,auto,1500,'stop');return m.writes.some(x=>x.operation==='stopInstances')},s=>{s.ReadStopMode.Catch[0].Next='FenceStopOd'});
 await pm2('refusal-stops',stops(auto,raceSpot,null,'failover-prep'),s=>{stopMode(s)[2].Next='FenceStopOd'});
 await pm2('operator-refusal-hidden',async doc=>(await ends(op(),'failover-prep')(doc)).r.status==='PASS',s=>cut(stopMode(s)[2],' and $not($exists($request.expectedHolder))',''));
 await pm2('operator-refusal-stops',stops(op(),raceSpot,null,'failover-prep'),s=>{s.StopModeChoice.Default='FenceStopOd'});
 await pm2('supervision-deadline',async doc=>{const m=runningOd('od-active',OD);m.store.set('day#2026-10-21',{pk:{S:'day#2026-10-21'},odDeadline:{N:String(m.now-1)}});await replay(doc,m,{...auto,action:'supervise'},1500,'stop');return m.o.odState==='running'},s=>{s.PathChoice.Choices=s.PathChoice.Choices.filter(x=>x.Next!=='FenceStopOd')});
}
{
 // #252. The hook of a host that ended without a warning asks for the prepare once, and every clause of that branch holds one case back.
 const next='i-0000000000000000b',branch=st=>st.SignalDispatch.Choices[1],guardDoc=()=>readDoc('origin-guard');
 const pm=async(label,run,edit)=>{assert.equal(await run(guardDoc()),false,label+': the control keeps the property');controls++;const d=guardDoc();edit(d.States);assert.equal(await run(d),true,label+': the mutant breaks it');killed++;byType['unannounced-end-'+label]=1};
 const cut=(c,from,to='true')=>{assert.equal(c.Condition.split(from).length,2,'once: '+from);c.Condition=c.Condition.replace(from,()=>to)};
 const asks=(extra,at,edit=()=>{},input)=>async doc=>{const m=endedSpot(extra,{},at);edit(m);const r=input?await replay(doc,m,input(m),1500,'guard-hook'):await hookRun(m,doc);assert.equal(r.status,'PASS',m.trace.slice(-5).join(','));return preparesOf(m)>0};
 const inMode=state=>m=>{m.store.get('mode').state.S=state},starts=n=>({day:{pk:{S:'day#2026-10-21'},starts:{N:n}}});
 await pm('branch-removed',async doc=>!await asks()(doc),st=>{st.SignalDispatch.Choices.pop()});
 await pm('released',async doc=>!await asks()(doc),st=>{branch(st).Next='Release'});
 await pm('any-signal',asks({},undefined,undefined,m=>signalOf(m,'EC2 Instance Rebalance Recommendation')),st=>cut(branch(st),"$signalField='terminatingAt'"));
 await pm('held-address',asks({holder:next,spots:['i-00000000000000002',next]}),st=>cut(branch(st),"$holder=''"));
 for(const state of ['failover-prep','od-active','failback','degraded','off'])await pm('mode-'+state,asks({},undefined,inMode(state)),st=>cut(branch(st),"$mode.state.S='spot-active'"));
 await pm('host-not-stopped',asks({odState:'stopping'}),st=>cut(branch(st),"$instances[InstanceId='"+vars.od_instance_id+"'][0].State.Name='stopped'"));
 await pm('starts-spent',asks(starts('3')),st=>cut(branch(st),'$number($tickDay.starts.N)<3'));
 await pm('starts-one-more',asks(starts('3')),st=>cut(branch(st),'$number($tickDay.starts.N)<3','$number($tickDay.starts.N)<4'));
 await pm('starts-one-less',async doc=>!await asks(starts('2'))(doc),st=>cut(branch(st),'$number($tickDay.starts.N)<3','$number($tickDay.starts.N)<2'));
 await pm('first-start',async doc=>!await asks()(doc),st=>cut(branch(st),'$not($exists($tickDay.starts.N))','false'));
 await pm('late-evening',asks({},'2026-10-21T12:40:00.000Z'),st=>cut(branch(st),"$fromMillis($millis(),'[H01]:[m01]','+0900')<'21:40'"));
 await pm('early-morning',asks({},'2026-10-20T21:59:59.000Z'),st=>cut(branch(st),"$fromMillis($millis(),'[H01]:[m01]','+0900')>='07:00'"));
 await pm('weekend',asks({},'2026-10-24T05:44:41.000Z'),st=>cut(branch(st),"$number($fromMillis($millis(),'[F1]','+0900'))<=5"));
}
{
 // #263. A check that ends without a pass asks for the On-Demand host once, and only a result that says something about the host does.
 const openDoc=()=>readDoc('day-open'),choice=st=>st.SpotSmokeChoice,list="['Success','Failed','TimedOut','Pending','InProgress','Delayed']";
 const pm=async(label,run,edit)=>{assert.equal(await run(openDoc()),false,label+': the control keeps the property');controls++;const d=openDoc();edit(d.States);assert.equal(await run(d),true,label+': the mutant breaks it');killed++;byType['failed-check-'+label]=1};
 const swap=(st,from,to)=>{const c=choice(st).Choices[2];assert.equal(c.Condition.split(from).length,2,'once: '+from);c.Condition=c.Condition.replace(from,()=>to)};
 const asks=(check,edit)=>async doc=>{const m=morning(check);if(edit)edit(m);const r=await openRun(m,doc);assert.equal(r.status,'FAIL',m.trace.slice(-5).join(','));return preparesOf(m)>0},not=run=>async doc=>!await run(doc);
 await pm('closed',not(asks(checkEnds('Failed',1))),st=>{choice(st).Default='Failure'});
 await pm('attested',async doc=>{const m=morning(checkEnds('Failed',1));await openRun(m,doc);return m.store.has('ready#'+SPOT)},st=>{choice(st).Default='AttestSpot'});
 for(const status of ['Success','Failed','TimedOut','Pending','InProgress','Delayed'])await pm('not-for-'+status,not(asks(checkEnds(status,1))),st=>swap(st,list,list.replace("'"+status+"'","'-'")));
 for(const status of ['Cancelled','Cancelling','Unknown'])await pm('for-'+status,asks(checkEnds(status)),st=>swap(st,list,list.replace(']',",'"+status+"']")));
 await pm('for-any-status',asks(checkEnds('Cancelled')),st=>{choice(st).Choices.pop()});
 const during=change=>m=>{m.o.midHook=async(s,x)=>{if(s==='SpotSmokeRead')change(x)}};
 for(const[label,change]of[['maintenance',x=>x.store.set('maintenance',{pk:{S:'maintenance'}})],['disarmed',x=>{x.store.get('mode').enabled.BOOL=false}],['mode',x=>{x.store.get('mode').state.S='failover-prep'}],['lease',x=>x.store.delete('lock#runtime')]])
  await pm('unfenced-'+label,asks(checkEnds('Failed',1),during(change)),st=>{choice(st).Default='OpenMissed'});
 for(const state of ['SpotSmoke','SpotSmokeRead'])await pm('unknown-'+state,asks(checkEnds('Failed',1),m=>Object.assign(m.o,{failAt:state,error:'Ssm.AccessDeniedException'})),st=>{st[state].Catch[0].Next='FenceOpenMissed'});
}
{
 const {apiReleaseMutants}=await import('./api-release.mutation.mjs');const n=await apiReleaseMutants();killed+=n;byType['api-release-behavior']=n;
}
console.log('RESULT: ASL MUTATION PASS '+killed+'/'+killed+' killed; unmutated controls='+controls+'; '+JSON.stringify(byType)+'; real AWS calls=0');
