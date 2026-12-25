// The api-release workflow and origin-guard's meeting with it, replayed offline on a small model of the ECS service: a DAEMON
// at 0 / 100 percent stops the previous task first, then starts the new one. Fake IDs only. Run by runtime-asl.test.mjs.
import assert from 'node:assert/strict';
import {readDoc,fixture,replay,contract,vars,ddbReservedWords,unescapedReserved} from './runtime-asl.test.mjs';
export const OD=vars.od_instance_id,SPOT='i-00000000000000002';
const td=(family,n)=>`arn:aws:ecs:ap-northeast-1:111111111111:task-definition/${family}:${n}`;
export const LIVE=td('ec-portfolio-demo-api',42),NEW=td('ec-portfolio-demo-api',43);
export const OLD_SHA='a'.repeat(40),NEW_SHA='b'.repeat(40);
export const NOW=Date.parse('2026-10-21T02:00:00.000Z'); // Wednesday 11:00 JST
const RELEASE_VARS={timeout_seconds:900,write_window_ms:900000,lease_ms:1500000};
export const releaseDoc=()=>readDoc('api-release',RELEASE_VARS);
export const input=(over={})=>({trigger:'manual',scheduledTime:'2026-10-21T02:00:00Z',imageSha:NEW_SHA,expectedCurrentSha:OLD_SHA,migration:false,...over});
const image=tag=>vars.expected_image_repository+':'+tag;
// As ECS describes a registered task definition: the settings, the empty lists it adds, and the read-only fields.
export const described=(family,revision,tag,edit=x=>x)=>edit({TaskDefinitionArn:td(family,revision),Family:family,Revision:revision,Status:'ACTIVE',NetworkMode:'host',RequiresCompatibilities:['EC2'],Compatibilities:['EC2'],RequiresAttributes:[{Name:'ecs.capability.x'}],RegisteredAt:'2026-10-01T00:00:00Z',RegisteredBy:'arn:aws:iam::111111111111:role/x',
 ExecutionRoleArn:'arn:aws:iam::111111111111:role/ec-portfolio-demo-ecs-task-execution',Volumes:[],PlacementConstraints:[],ContainerDefinitions:[
  {Name:'valkey',Image:'valkey/valkey@sha256:'+'1'.repeat(64),Cpu:0,MemoryReservation:128,Environment:[],MountPoints:[],PortMappings:[{ContainerPort:6379,HostPort:6379,Protocol:'tcp'}]},
  {Name:'api',Image:image(tag),Cpu:0,MemoryReservation:1024,StopTimeout:30,Environment:[{Name:'DB_NAME',Value:'x'},{Name:'SERVER_ADDRESS',Value:'127.0.0.1'}],Secrets:[{Name:'DB_PASSWORD',ValueFrom:'arn:aws:ssm:ap-northeast-1:111111111111:parameter/x'}],DependsOn:[{ContainerName:'valkey',Condition:'HEALTHY'}],MountPoints:[]}]});
const production=(state='spot-active')=>({pk:{S:'mode'},enabled:{BOOL:true},scope:{S:'production'},approvalRef:{S:'MOCK-production'},state:{S:state}});
// images: what a task of that image does. ready: seconds from its creation to its first passing smoke; never: it runs but is
// never ready; unplaced: every start fails, about every 20 s.
export function world(options={}){
 const o={images:{[NEW_SHA]:{ready:110},[OLD_SHA]:{ready:80}},liveTag:OLD_SHA,template:x=>x,live:x=>x,inEcr:[OLD_SHA,NEW_SHA],desiredSha:OLD_SHA,restorable:NOW-240000,retention:1,...options};
 const m=fixture({now:NOW,mode:production(),holder:SPOT,desired:1,spots:[SPOT],...o.fixture});
 const defs=new Map([[LIVE,described('ec-portfolio-demo-api',42,o.liveTag,o.live)],['template',described(vars.template_family,7,vars.template_image_tag,o.template)]]);
 const w={o,m,defs,current:LIVE,since:-Infinity,updates:[],commands:new Map(),parameter:o.desiredSha,registered:[]};m.w=w;
 const tag=arn=>defs.get(arn).ContainerDefinitions.find(c=>c.Name==='api').Image.split(':').at(-1);
 const plan=()=>w.since===-Infinity?{ready:0}:(o.images[tag(w.current)]??{ready:80});
 const age=()=>(m.now-w.since)/1000;
 const drained=()=>o.drainAt!==undefined&&m.now>=o.drainAt;
 const running=()=>!drained()&&!plan().unplaced&&age()>=45;
 const failed=()=>plan().unplaced?Math.floor(age()/20):0;
 const base=m.call;
 m.call=async(resource,args,state)=>{
  const op=resource.split(':').at(-1),record=()=>{m.calls.push({resource,args,state,attempt:m.attempt??0});if(o.midHook2)o.midHook2(state,m)};
  const mine=['describeServices','describeTaskDefinition','describeImages','registerTaskDefinition','updateService','getParameter','putParameter','sendCommand','getCommandInvocation','describeDBInstances'];
  if(!mine.includes(op)){if(o.midHook2)o.midHook2(state,m);return base(resource,args,state)}
  record();m.now+=300;
  const error=o.errors?.[state]?.shift();if(error&&!error.applied)throw Object.assign(Error('mock'),{awsError:error.error});
  const done=result=>{if(error?.applied)throw Object.assign(Error('mock lost response'),{awsError:error.error});return result};
  if(op==='describeServices')return {Services:[{ServiceName:vars.ecs_service_name,TaskDefinition:w.current,DesiredCount:drained()?0:1,RunningCount:running()?1:0,PendingCount:0,Deployments:[{Status:'PRIMARY',TaskDefinition:w.current,DesiredCount:1,RunningCount:running()?1:0,PendingCount:0,FailedTasks:failed()}],...o.service}]};
  if(op==='describeTaskDefinition'){const key=args.TaskDefinition===vars.template_family?'template':args.TaskDefinition;assert.ok(defs.has(key),'known task definition '+key);return {TaskDefinition:structuredClone(defs.get(key))}}
  if(op==='describeImages'){assert.equal(args.RepositoryName,vars.image_repository_name);assert.ok(Array.isArray(args.ImageIds));for(const id of args.ImageIds){assert.match(id.ImageTag,/^[0-9a-f]{40}$/);if(!o.inEcr.includes(id.ImageTag))throw Object.assign(Error('mock'),{awsError:'Ecr.ImageNotFoundException'})}return {ImageDetails:args.ImageIds}}
  if(op==='describeDBInstances')return {DbInstances:[{DbInstanceIdentifier:vars.db_instance_identifier,DbInstanceStatus:m.o.dbStatus,BackupRetentionPeriod:o.retention,...(o.restorable===null?{}:{LatestRestorableTime:new Date(o.restorable).toISOString().replace('.000Z','Z')})}]};
  if(op==='getParameter'){assert.deepEqual(args,{Name:vars.desired_image_parameter});return {Parameter:{Name:args.Name,Value:w.parameter,Version:9}}}
  if(op==='getCommandInvocation'){const c=w.commands.get(args.CommandId);const ok=running()&&c.td===w.current&&c.sha===tag(w.current)&&!plan().never&&age()>=plan().ready&&!o.siteDown?.(w,m);if(o.answer)return o.answer;return o.commandStuck?{Status:'InProgress',ResponseCode:-1}:{Status:ok?'Success':'Failed',ResponseCode:ok?0:1}}
  m.writes.push({operation:op,args,state,at:m.now});
  if(op==='registerTaskDefinition'){for(const k of ['TaskDefinitionArn','Revision','Status','RegisteredAt','RegisteredBy','RequiresAttributes','Compatibilities'])assert.ok(!(k in args),'read-only field registered '+k);const arn=td(args.Family,43+w.registered.length);w.registered.push(args);defs.set(arn,{...structuredClone(args),TaskDefinitionArn:arn,Revision:43,Status:'ACTIVE',Compatibilities:['EC2'],RequiresAttributes:[],RegisteredAt:'x',RegisteredBy:'x'});return done({TaskDefinition:structuredClone(defs.get(arn))})}
  if(op==='updateService'){assert.deepEqual([args.Cluster,args.Service,Object.keys(args).length],[vars.ecs_cluster_arn,vars.ecs_service_name,3]);assert.ok(defs.has(args.TaskDefinition));w.updates.push({td:args.TaskDefinition,at:m.now});if(w.current!==args.TaskDefinition){w.current=args.TaskDefinition;w.since=m.now}return done({})}
  if(op==='putParameter'){assert.deepEqual(Object.keys(args).sort(),['Name','Overwrite','Type','Value']);assert.equal(args.Name,vars.desired_image_parameter);w.parameter=args.Value;return done({Version:10})}
  if(op==='sendCommand'){assert.equal(args.DocumentName,vars.spot_smoke_document_name);assert.deepEqual([args.InstanceIds,args.Parameters.checkMode,args.Parameters.expectedImageRepository],[[SPOT],['endToEnd'],[vars.expected_image_repository]]);const id='command-'+m.calls.length;w.commands.set(id,{td:args.Parameters.expectedTaskDefinitionArn[0],sha:args.Parameters.expectedImageSha[0]});return done({Command:{CommandId:id}})}
 };
 return m;
}
let active;
export const run=async(m,over={},doc=active,execution='release')=>{const r=await replay(doc,m,typeof over==='function'?over(input()):input(over),2000,execution);r.result=r.status==='PASS'?r.output.result:r.error;return r};
const ops=(m,name)=>m.writes.filter(x=>x.operation===name);
const unchanged=m=>{assert.equal(m.w.current,LIVE);assert.equal(m.w.parameter,OLD_SHA);for(const op of ['registerTaskDefinition','updateService','putParameter'])assert.equal(ops(m,op).length,0,op)};
const recorded=m=>{const r=m.store.get('ready#'+SPOT);return [r?.sha.S,r?.taskDefinition.S]};
const free=m=>assert.ok(!m.store.has('lock#runtime'),'lease released');

// The definitions are arguments so that api-release.mutation.mjs can run the same tests on changed ones.
export async function apiReleaseTests(test,{release=releaseDoc(),guard=readDoc('origin-guard')}={}){
 const doc=active=release;
 await test('api-release/graph and fences',()=>contract(doc,'api-release'));
 await test('api-release/DynamoDB expressions never use a reserved word unescaped',()=>assert.deepEqual(unescapedReserved(doc,ddbReservedWords()),[]));
 await test('api-release/it calls nothing that starts, stops or moves a host, the database or the address',()=>{
  const calls=new Set(Object.values(doc.States).filter(s=>s.Type==='Task').map(s=>s.Resource.split(':').slice(-2).join(':')));
  assert.deepEqual([...calls].filter(c=>!/:(get|describe)/.test(c)).sort(),['dynamodb:transactWriteItems','ecs:registerTaskDefinition','ecs:updateService','ssm:putParameter','ssm:sendCommand']);
  for(const s of Object.values(doc.States))for(const item of s.Arguments?.TransactItems??[])assert.ok(!item.Update||item.Update.Key.pk.S!=='mode','mode is never written');
 });
 await test('api-release/released: the template with the new image alone, checked end to end, recorded, lease back',async()=>{
  const m=world();const r=await run(m);assert.equal(r.result,'RELEASED',m.trace.slice(-6).join(','));
  assert.deepEqual(r.output,{result:'RELEASED',reason:'',previousSha:OLD_SHA,restorableAt:'',imageSha:NEW_SHA});
  const {TaskDefinitionArn,Family,Revision,Status,Compatibilities,RequiresAttributes,RegisteredAt,RegisteredBy,...settings}=described(vars.template_family,7,NEW_SHA);
  assert.deepEqual(m.w.registered,[{...settings,Family:'ec-portfolio-demo-api'}]);
  assert.deepEqual(m.w.updates.map(x=>x.td),[NEW]);assert.equal(m.w.current,NEW);assert.equal(m.w.parameter,NEW_SHA);free(m);
  assert.deepEqual([...recorded(m),m.store.get('instance#'+SPOT)?.healthFailures?.N],[NEW_SHA,NEW,'0']);
  assert.ok(m.now-m.w.updates[0].at<150000);assert.ok(ops(m,'sendCommand').every(x=>x.at-m.w.updates[0].at>=45000),'no check before the new task runs');assert.ok(ops(m,'sendCommand').length>=4);
 });
 await test('api-release/a setting the template gained is registered too',async()=>{
  const role='arn:aws:iam::111111111111:role/ec-portfolio-demo-api-task';const m=world({template:x=>({...x,TaskRoleArn:role,SomethingNew:{A:1}})});
  assert.equal((await run(m,{imageSha:OLD_SHA})).result,'RELEASED');assert.deepEqual([m.w.registered[0].TaskRoleArn,m.w.registered[0].SomethingNew],[role,{A:1}]);
 });
 await test('api-release/settings: the same image is released again when the template changed',async()=>{
  const m=world({template:x=>{x.ContainerDefinitions[1].Environment.push({Name:'NEW_SETTING',Value:'on'});return x}});const r=await run(m,{imageSha:OLD_SHA});
  assert.equal(r.result,'RELEASED');assert.equal(m.w.current,NEW);assert.deepEqual(m.calls.find(c=>c.state==='ReadImages').args.ImageIds,[{ImageTag:OLD_SHA}]);assert.equal(ops(m,'putParameter').length,0,'the parameter already names this image');
 });
 // One release changes the image or the settings, never both.
 const setting=x=>{x.ContainerDefinitions[1].Environment.push({Name:'NEW_SETTING',Value:'on'});return x};
 for(const[label,template,over]of[['a variable',setting,{}],['a secret',x=>{x.ContainerDefinitions[1].Secrets=[...x.ContainerDefinitions[1].Secrets??[],{Name:'NEW_SECRET',ValueFrom:'arn:aws:ssm:ap-northeast-1:111111111111:parameter/x'}];return x},{}],
  ['the task role',x=>({...x,TaskRoleArn:'arn:aws:iam::111111111111:role/ec-portfolio-demo-api-task'}),{}],['the image of the other container',x=>{x.ContainerDefinitions[0].Image='valkey/valkey@sha256:'+'2'.repeat(64);return x},{}],['a setting that is gone',x=>{x.ContainerDefinitions[1].Environment.pop();return x},{}],['a variable, with a migration',setting,{migration:true}]])
  await test('api-release/settings pending: a new image is refused while the template changed '+label,async()=>{
   const m=world({template,restorable:NOW-3600000});const r=await run(m,over);assert.deepEqual([r.result,r.output.reason],['SETTINGS_PENDING','settings-not-released']);unchanged(m);free(m);assert.equal(ops(m,'sendCommand').length,0);assert.ok(!m.calls.some(c=>c.state==='ReadImages'));
  });
 const later=n=>({scheduledTime:`2026-10-21T02:${20+n}:00Z`});
 await test('api-release/settings pending: the settings alone, then the image',async()=>{
  const m=world({template:setting});assert.equal((await run(m)).result,'SETTINGS_PENDING');
  assert.equal((await run(m,{imageSha:OLD_SHA,...later(1)},doc,'settings')).result,'RELEASED');assert.equal(m.w.parameter,OLD_SHA);
  assert.equal((await run(m,later(2),doc,'image')).result,'RELEASED');assert.equal(m.w.parameter,NEW_SHA);assert.equal(m.w.registered.length,2);
 });
 await test('api-release/settings pending: settings that were taken back hold the next image until the template goes back',async()=>{
  let fails=true;const m=world({template:setting,siteDown:w=>fails&&w.current!==LIVE});
  assert.equal((await run(m,{imageSha:OLD_SHA})).result,'ROLLED_BACK');assert.equal(m.w.current,LIVE);fails=false;
  assert.equal((await run(m,later(1),doc,'image')).result,'SETTINGS_PENDING');assert.equal(m.w.current,LIVE);
  m.w.defs.set('template',described(vars.template_family,8,vars.template_image_tag));assert.equal((await run(m,later(2),doc,'again')).result,'RELEASED');
 });
 await test('api-release/an earlier image is released again like a new one, and waits for pending settings too',async()=>{
  const m=world({liveTag:NEW_SHA,desiredSha:NEW_SHA}),back={imageSha:OLD_SHA,expectedCurrentSha:NEW_SHA};assert.equal((await run(m,back)).result,'RELEASED');assert.equal(m.w.parameter,OLD_SHA);
  const pending=world({liveTag:NEW_SHA,desiredSha:NEW_SHA,template:setting});assert.equal((await run(pending,back)).result,'SETTINGS_PENDING');assert.equal(pending.w.updates.length,0);
 });
 await test('api-release/a new image is released when only the order of the variables differs',async()=>{const m=world({live:x=>{x.ContainerDefinitions[1].Environment.reverse();return x}});assert.equal((await run(m)).result,'RELEASED')});
 for(const[label,options]of[['the same revision',{}],['the variables in another order',{live:x=>{x.ContainerDefinitions[1].Environment.reverse();return x}}]])
  await test('api-release/already live: checked and not replaced, '+label,async()=>{
   const m=world(options);const r=await run(m,{imageSha:OLD_SHA});assert.equal(r.result,'ALREADY_LIVE');unchanged(m);free(m);assert.equal(ops(m,'sendCommand').length,1);assert.deepEqual(recorded(m),[OLD_SHA,LIVE]);
  });
 await test('api-release/already live: a run that ended before its record is completed',async()=>{
  const m=world({liveTag:NEW_SHA});const r=await run(m);assert.equal(r.result,'ALREADY_LIVE');assert.equal(m.w.parameter,NEW_SHA);assert.equal(m.w.updates.length,0);free(m);
 });
 await test('api-release/already live but not healthy is a failure, and changes nothing',async()=>{
  const m=world({siteDown:()=>true});const r=await run(m,{imageSha:OLD_SHA});assert.equal(r.result,'Runtime.Failed');unchanged(m);free(m);
 });
 await test('api-release/base changed: another image serves than the one that was tested',async()=>{
  const m=world();const r=await run(m,{expectedCurrentSha:'c'.repeat(40)});assert.equal(r.result,'BASE_CHANGED');unchanged(m);free(m);
  const both=world({template:setting});assert.equal((await run(both,{expectedCurrentSha:'c'.repeat(40)})).result,'BASE_CHANGED');unchanged(both);
 });
 for(const[label,inEcr]of[['the new image',[OLD_SHA]],['the image to go back to',[NEW_SHA]]])
  await test('api-release/no image: '+label+' is not in the repository',async()=>{const m=world({inEcr});const r=await run(m);assert.equal(r.result,'NO_IMAGE');unchanged(m);free(m);assert.equal(m.calls.filter(c=>c.state==='ReadImages').length,1)});
 // Backup: only for a migration, and only a recent restore point counts.
 for(const[label,options,migration,want]of[['recent',{},true,'RELEASED'],['15 minutes old',{restorable:NOW-890000},true,'RELEASED'],['too old',{restorable:NOW-920000},true,'NO_BACKUP'],['none',{restorable:null},true,'NO_BACKUP'],['backups off',{retention:0},true,'NO_BACKUP'],['too old without a migration',{restorable:NOW-920000},false,'RELEASED']])
  await test('api-release/backup '+label,async()=>{const m=world(options);const r=await run(m,{migration});assert.equal(r.result,want);free(m);if(want==='NO_BACKUP')unchanged(m);else assert.equal(r.output.restorableAt,migration?new Date(options.restorable??NOW-240000).toISOString().replace('.000Z','Z'):'')});
 // Hours, JST: weekdays from 08:05 until 21:30. Outside them nothing is read but the mode, and nothing waits.
 for(const[at,want]of[['2026-10-21T08:04:59',0],['2026-10-21T08:05:00',1],['2026-10-21T21:29:00',1],['2026-10-21T21:30:00',0],['2026-10-23T12:00:00',1],['2026-10-24T12:00:00',0],['2026-10-25T12:00:00',0],['2026-10-21T02:00:00',0]])
  await test('api-release/hours '+at,async()=>{
   const now=Date.parse(at+'.000+09:00');const m=world({fixture:{now},restorable:now});const r=await run(m);assert.equal(r.result,want?'RELEASED':'NOT_NOW');
   if(!want){assert.equal(r.output.reason,'not-serving');unchanged(m);assert.equal(m.now,now);assert.equal(m.writes.length,0);assert.deepEqual([...new Set(m.calls.map(c=>c.state))],['ReadMode','ReadMaintenance'])}
  });
 for(const state of ['off','failover-prep','od-active','failback','day-close','degraded'])
  await test('api-release/not now in '+state,async()=>{const m=world({fixture:{mode:production(state)}});const r=await run(m);assert.equal(r.result,'NOT_NOW');assert.equal(r.output.reason,'not-serving');unchanged(m);assert.equal(m.writes.length,0)});
 await test('api-release/not now in a rehearsal',async()=>{const m=world({fixture:{mode:{...production(),scope:{S:'rehearsal'},armedUntil:{S:new Date(NOW+3600000).toISOString()}}}});const r=await run(m);assert.equal(r.output.reason,'not-serving');assert.equal(m.writes.length,0)});
 for(const[label,edit]of[['maintenance',{fixture:{maintenance:true}}],['not armed',{fixture:{mode:{...production(),enabled:{BOOL:false}}}}]])
  await test('api-release/not now: '+label,async()=>{const m=world(edit);const r=await run(m);assert.deepEqual(r.output,{result:'NOT_NOW',reason:'not-armed'});unchanged(m);assert.equal(m.writes.length,0)});
 for(const[label,options]of[['the On-Demand host runs',{fixture:{odState:'running'}}],['the address is not on the Spot host',{fixture:{holder:OD}}],['two Spot hosts',{fixture:{spots:[SPOT,'i-00000000000000003']}}],['a foreign profile',{fixture:{badSpotProfile:true}}],
  ['a noticed Spot host',{fixture:{instanceRecord:{pk:{S:'instance#'+SPOT},interruptionAt:{N:String(NOW-1000)}}}}],['a terminating Spot host',{fixture:{instanceRecord:{pk:{S:'instance#'+SPOT},terminatingAt:{N:String(NOW-1000)}}}}],
  ['the database is not available',{fixture:{dbStatus:'backing-up'}}],['the holder is not healthy',{fixture:{spotNeverReady:true}}],['the holder shuts down',{fixture:{spotState:'shutting-down'}}],['the service is being drained',{service:{DesiredCount:0}}],['no task runs',{service:{RunningCount:0}}],['a task is pending',{service:{PendingCount:1}}],['another deployment is open',{service:{Deployments:[{Status:'PRIMARY'},{Status:'ACTIVE'}]}}]])
  await test('api-release/not now: '+label,async()=>{const m=world({...options});const r=await run(m);assert.equal(r.result,'NOT_NOW',m.trace.at(-3));assert.equal(r.output.reason,'not-serving');unchanged(m);free(m)});
 // The lease.
 const held=(ms,owner='arn:aws:states:ap-northeast-1:111111111111:execution:ec-portfolio-demo-od-standby:x')=>({pk:{S:'lock#runtime'},owner:{S:owner},lockToken:{S:'t'},expiresAt:{N:String(NOW+ms)}});
 await test('api-release/lease: a busy one is waited for, 120 s, then not now',async()=>{
  const busy=world({fixture:{lock:held(9e6)}});const r=await run(busy);assert.equal(r.result,'NOT_NOW');assert.equal(r.output.reason,'lease-busy');unchanged(busy);assert.equal(busy.store.get('lock#runtime').lockToken.S,'t');assert.ok(busy.now-NOW>=120000&&busy.now-NOW<180000);
  const freed=world({fixture:{lock:held(9e6)},midHook2:(state,m)=>{if(state==='Bootstrap'&&m.now>NOW+50000)m.store.delete('lock#runtime')}});assert.equal((await run(freed)).result,'RELEASED');
 });
 await test('api-release/lease: an error that is not a refusal fails at once',async()=>{const m=world({fixture:{failAt:'Bootstrap',error:'DynamoDb.AccessDeniedException'}});const r=await run(m);assert.equal(r.result,'Runtime.Failed');assert.equal(m.calls.filter(c=>c.state==='Bootstrap').length,1);unchanged(m)});
 await test('api-release/the same request twice is released once',async()=>{const m=world();assert.equal((await run(m)).result,'RELEASED');const n=m.w.updates.length;const again=await run(m,{},doc,'again');assert.equal(again.result,'NOT_NOW');assert.equal(m.w.updates.length,n)});
 // Input.
 for(const[label,edit]of[['no field',x=>({trigger:x.trigger,scheduledTime:x.scheduledTime})],['an extra field',x=>({...x,force:true})],['another trigger',x=>({...x,trigger:'scheduler'})],['a base in a list',x=>({...x,expectedCurrentSha:[OLD_SHA]})],['a tag',x=>({...x,imageSha:'latest'})],['a short SHA',x=>({...x,imageSha:'b'.repeat(12)})],['no base',x=>({...x,expectedCurrentSha:'none'})],['migration as text',x=>({...x,migration:'false'})],['a SHA in a list',x=>({...x,imageSha:[NEW_SHA]})]])
  await test('api-release/input refused: '+label,async()=>{const m=world();const r=await run(m,edit);assert.equal(r.result,'BadInput');assert.equal(m.writes.length,0);unchanged(m)});
 // The template.
 for(const[label,template]of[['a real image',x=>{x.ContainerDefinitions[1].Image=image(OLD_SHA);return x}],['another repository',x=>{x.ContainerDefinitions[1].Image='111111111111.dkr.ecr.ap-northeast-1.amazonaws.com/other:'+vars.template_image_tag;return x}],['no api container',x=>{x.ContainerDefinitions.pop();return x}],['inactive',x=>({...x,Status:'INACTIVE'})],['another family',x=>({...x,Family:'other'})]])
  await test('api-release/template refused: '+label,async()=>{const m=world({template});const r=await run(m);assert.equal(r.result,'Runtime.Failed');unchanged(m);free(m)});
 // Going back.
 const back=(r,m)=>{assert.equal(r.status,'FAIL');assert.equal(r.result,'ROLLED_BACK',m.trace.slice(-8).join(','));assert.deepEqual(m.w.updates.map(x=>x.td),[NEW,LIVE]);assert.equal(m.w.current,LIVE);assert.equal(m.w.parameter,OLD_SHA);free(m)};
 await test('api-release/rolled back: an image that is never ready, within 6 min 30 s',async()=>{
  const m=world({images:{[NEW_SHA]:{never:true},[OLD_SHA]:{ready:136}}});const r=await run(m);back(r,m);
  const [first,second]=m.w.updates;assert.ok(second.at-first.at>=240000&&second.at-first.at<=270000,String(second.at-first.at));assert.ok(m.now-first.at<=435000,String(m.now-first.at));
  assert.deepEqual(recorded(m),[OLD_SHA,LIVE]);assert.ok(ops(m,'sendCommand').every(x=>x.at<second.at||x.at-second.at>=45000));
 });
 await test('api-release/rolled back early when ECS cannot start the task',async()=>{const m=world({images:{[NEW_SHA]:{unplaced:true},[OLD_SHA]:{ready:80}}});const r=await run(m);back(r,m);assert.ok(m.w.updates[1].at-m.w.updates[0].at<70000)});
 await test('api-release/one failed start is not enough to go back',async()=>{const m=world();let polls=0;const call=m.call;m.call=async(...a)=>{const r=await call(...a);if(a[2]==='ReleaseReadService'&&polls++===0)r.Services[0].Deployments[0].FailedTasks=1;return r};assert.equal((await run(m)).result,'RELEASED')});
 for(const[label,errors]of[['the update is refused',{Deploy:[{error:'Ecs.AccessDeniedException'}]}],['the answer to the update is lost',{Deploy:[{error:'States.Timeout',applied:true}]}]])
  await test('api-release/rolled back when '+label,async()=>{const m=world({errors});const r=await run(m);assert.equal(r.result,'ROLLED_BACK');assert.equal(m.w.current,LIVE);assert.equal(m.w.updates.at(-1).td,LIVE);assert.equal(m.w.parameter,OLD_SHA);free(m)});
 for(const state of ['ReleaseReadGroup','ReleaseReadService','ReleaseSmoke','ReleaseSmokeRead','FenceReleaseSmoke'])
  await test('api-release/rolled back when the check itself fails at '+state,async()=>{const m=world(['ReleaseReadGroup','FenceReleaseSmoke'].includes(state)?{fixture:{failures:{[state]:Array(3).fill({error:'States.TaskFailed'})}}}:{errors:{[state]:Array(3).fill({error:'States.TaskFailed'})}});back(await run(m),m)});
 for(const[label,answer]of[['a success with an exit code',{Status:'Success',ResponseCode:1}],['a cancelled command',{Status:'Cancelled',ResponseCode:0}]])await test('api-release/'+label+' is not a pass',async()=>{const m=world({answer});assert.equal((await run(m)).result,'ROLLBACK_FAILED')});
 await test('api-release/failed starts of the previous revision do not count for the new one',async()=>{const m=world();let polls=0;const call=m.call;m.call=async(...a)=>{const r=await call(...a);if(a[2]==='ReleaseReadService'&&polls++===0)Object.assign(r.Services[0].Deployments[0],{TaskDefinition:LIVE,FailedTasks:3});return r};assert.equal((await run(m)).result,'RELEASED')});
 await test('api-release/a smoke that never answers is bounded',async()=>{const m=world({commandStuck:true});const r=await run(m);assert.equal(r.result,'ROLLBACK_FAILED');assert.equal(m.w.current,LIVE);free(m);assert.ok(m.now-NOW<900000)});
 await test('api-release/rollback failed: the previous revision is set and the lease is free for origin-guard',async()=>{
  const m=world({images:{[NEW_SHA]:{never:true},[OLD_SHA]:{never:true}}});const r=await run(m);assert.equal(r.result,'ROLLBACK_FAILED');assert.equal(m.w.current,LIVE);assert.equal(m.w.updates.length,2);free(m);assert.equal(m.w.parameter,OLD_SHA);assert.ok(!m.store.has('ready#'+SPOT));
 });
 await test('api-release/the slowest run ends inside its own time limit and before day-close',async()=>{
  const m=world({images:{[NEW_SHA]:{never:true},[OLD_SHA]:{never:true}},fixture:{lock:held(9e6)},midHook2:(state,x)=>{if(state==='Bootstrap'&&x.now>NOW+100000)x.store.delete('lock#runtime')}});
  assert.equal((await run(m)).result,'ROLLBACK_FAILED');assert.ok(m.now-NOW<840000,String(m.now-NOW));
 });
 await test('api-release/going back is tried again',async()=>{const m=world({images:{[NEW_SHA]:{never:true},[OLD_SHA]:{ready:80}},errors:{Rollback:[{error:'States.TaskFailed'},{error:'States.TaskFailed'}]}});const r=await run(m);assert.equal(r.result,'ROLLED_BACK');assert.equal(m.w.current,LIVE)});
 await test('api-release/a rollback that cannot be recorded is still a rollback',async()=>{const m=world({images:{[NEW_SHA]:{never:true},[OLD_SHA]:{ready:80}},fixture:{failAt:'AttestRollback'}});const r=await run(m);assert.equal(r.result,'ROLLED_BACK');free(m)});
 // The Spot host goes away. od-standby waits 120 s for the lease from the notice.
 for(const[label,after]of[['while the new task starts',20000],['while it is checked',100000]])
  await test('api-release/spot lost '+label+': the previous image for the failover, and the lease in time',async()=>{
   const m=world({drainAt:NOW+after});let released;const call=m.call;m.call=async(...a)=>{const r=await call(...a);if(a[2]==='Release')released=m.now;return r};
   const r=await run(m);back(r,m);assert.ok(released-(NOW+after)<75000,String(released-NOW-after));assert.ok(!m.store.has('ready#'+SPOT));
  });
 await test('api-release/spot lost by its terminate hook',async()=>{const m=world({midHook2:(state,x)=>{if(state==='ReleaseWait'||x.w.updates.length)x.o.spots=[]}});back(await run(m),m)});
 await test('api-release/spot lost while going back',async()=>{const m=world({images:{[NEW_SHA]:{never:true},[OLD_SHA]:{ready:80}},drainAt:NOW+280000});const r=await run(m);back(r,m)});
 // Someone else decides in between: no write passes a fence that no longer holds.
 await test('api-release/maintenance during the release stops every later write',async()=>{const m=world({midHook2:(state,x)=>{if(state==='ReleaseReadGroup')x.store.set('maintenance',{pk:{S:'maintenance'}})}});const r=await run(m);assert.equal(r.status,'FAIL');assert.deepEqual(m.w.updates.map(x=>x.td),[NEW]);assert.equal(m.w.parameter,OLD_SHA)});
 await test('api-release/a mode that moved before the update changes nothing',async()=>{const m=world({midHook2:(state,x)=>{if(state==='Register')x.store.get('mode').state.S='failover-prep'}});const r=await run(m);assert.equal(r.status,'FAIL');assert.equal(m.w.updates.length,0)});
 for(const state of ['AttestRelease','FenceSetDesired'])await test('api-release/a record that fails after the release is a failure, not a rollback: '+state,async()=>{const m=world({fixture:{failAt:state}});const r=await run(m);assert.equal(r.result,'Runtime.Failed');assert.equal(m.w.current,NEW);assert.equal(m.w.updates.length,1);free(m);const again=await run(Object.assign(m,{o:Object.assign(m.o,{failAt:undefined})}),{scheduledTime:'2026-10-21T02:20:00Z'},doc,'again');assert.equal(again.result,'ALREADY_LIVE');assert.equal(m.w.parameter,NEW_SHA)});

 // origin-guard meets a release (the STOPPED event of the replaced task, or a tick).
 const RELEASE='arn:aws:states:ap-northeast-1:111111111111:execution:ec-portfolio-demo-api-release:bbbbbbbbbbbb-1-1';
 const event=(source,type,detail)=>({trigger:'event',scheduledTime:new Date(NOW).toISOString(),event:{id:'MOCK-'+type.replace(/ /g,'-'),source,'detail-type':type,detail}});
 const stopped=event('aws.ecs','ECS Task State Change',{clusterArn:vars.ecs_cluster_arn,group:'service:'+vars.ecs_service_name,lastStatus:'STOPPED'}),tick={trigger:'scheduler',scheduledTime:new Date(NOW).toISOString()};
 const guarded=(lock,extra={})=>fixture({now:NOW,mode:production(),holder:SPOT,desired:1,spots:[SPOT],lock,...extra});
 for(const[label,request]of[['the stopped task',stopped],['a tick',tick]]){
  await test('origin-guard/'+label+' during a release ends quietly, with no write',async()=>{const m=guarded(held(1.5e6,RELEASE));const r=await replay(guard,m,request);assert.equal(r.status,'PASS');assert.deepEqual(r.output,{outcome:'api-release-in-progress'});assert.equal(m.writes.length,0);assert.equal(m.store.get('lock#runtime').owner.S,RELEASE);assert.ok(m.now-NOW>=120000)});
  await test('origin-guard/'+label+' takes the lease a release gave back in time',async()=>{const m=guarded(held(1.5e6,RELEASE),{midHook:async(state,x)=>{if(state==='Bootstrap'&&x.now>NOW+50000)x.store.delete('lock#runtime')}});const r=await replay(guard,m,request);assert.equal(r.status,'PASS');assert.ok(m.trace.includes('RefreshHolder'))});
  await test('origin-guard/'+label+' still fails on the lease of another workflow',async()=>{const m=guarded(held(1.5e6));const r=await replay(guard,m,request);assert.equal(r.status,'FAIL')});
 }
 await test('origin-guard/an owner that only looks like a release still fails',async()=>{for(const owner of [RELEASE.replace('api-release','api-release-x'),RELEASE.replace('ec-portfolio-demo-api-release','x-ec-portfolio-demo-api-release')]){const m=guarded(held(1.5e6,owner));assert.equal((await replay(guard,m,stopped)).status,'FAIL',owner)}});
 await test('origin-guard/a Spot notice or a launch that a release kept out still fails',async()=>{
  for(const request of [event('aws.ec2','EC2 Spot Instance Interruption Warning',{'instance-id':SPOT}),event('aws.autoscaling','EC2 Instance Launch Successful',{AutoScalingGroupName:vars.asg_name})]){const m=guarded(held(1.5e6,RELEASE));assert.equal((await replay(guard,m,request)).status,'FAIL',request.event.id)}
 });
 await test('origin-guard/a failed read of the lease still fails',async()=>{const m=guarded(held(1.5e6,RELEASE),{failAt:'ReadBusyLease'});assert.equal((await replay(guard,m,stopped)).status,'FAIL')});
}
