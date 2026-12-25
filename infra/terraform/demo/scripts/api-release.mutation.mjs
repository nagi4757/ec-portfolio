#!/usr/bin/env node
// Every mutant of the api-release workflow, and of origin-guard's meeting with it, must fail api-release.test.mjs with an
// assertion. Conditions lose one part at a time; the other mutants change one edge or value. Offline, fake IDs only.
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {apiReleaseTests,releaseDoc} from './api-release.test.mjs';
import {readDoc} from './runtime-asl.test.mjs';
// Top-level "and" parts of a condition: not inside brackets, not inside a string.
export function parts(text){const out=[];let depth=0,quote='',from=0;for(let i=0;i<text.length;i++){const c=text[i];if(quote){if(c===quote)quote='';continue}if(c==="'"||c==='"'){quote=c;continue}if('([{'.includes(c))depth++;if(')]}'.includes(c))depth--;if(!depth&&text.startsWith(' and ',i)){out.push(text.slice(from,i));from=i+5}}out.push(text.slice(from));return out}
const CONDITIONS={release:['ValidateInput','Begin','ServingGate','TemplateGate','ReleaseChoice','BackupGate','ReleaseState','ReleaseSmokeChoice','RollbackState','DesiredChoice'],guard:['BusyLeaseChoice']};
// Parts another check repeats: the run ends the same way without them, only later or under another name.
const REPEATED=[];
function conditionMutants(){
 const list=[],docs={release:releaseDoc(),guard:readDoc('origin-guard')};
 for(const[which,names]of Object.entries(CONDITIONS))for(const name of names)docs[which].States[name].Choices.forEach((choice,i)=>{
  const all=parts(choice.Condition.slice(3,-3));
  all.forEach((part,j)=>{if(name==='ValidateInput'&&!/\$request\.(imageSha|expectedCurrentSha|migration)|trigger='manual'$|\$keys/.test(part))return;const label=`${name}[${i}] without: ${part}`;list.push([label,d=>{d[which].States[name].Choices[i].Condition='{% '+all.map((x,k)=>k===j?'true':x).join(' and ')+' %}'}])});
 });
 return list;
}
const R=d=>d.release.States,next=(name,to)=>d=>{R(d)[name].Next=to},fallback=(name,to)=>d=>{R(d)[name].Default=to},caught=(name,to,i=0)=>d=>{R(d)[name].Catch[i].Next=to};
const text=(name,from,to)=>d=>{const s=R(d)[name],before=JSON.stringify(s),after=before.split(from).join(to);if(before===after)throw Error('Mutant text absent: '+name+' '+from);R(d)[name]=JSON.parse(after)};
const EDGES=[
 ['the hours start later',text('Begin','08:05','08:06')],['the hours end later',text('Begin','21:30','21:31')],['Saturday is a weekday',text('Begin','<=5','<=6')],
 ['a busy lease is a failure',fallback('BootstrapBusy','Failed')],['every bootstrap error is a busy lease',d=>{R(d).Bootstrap.Catch=[{ErrorEquals:['States.ALL'],Next:'BootstrapBusy'}]}],
 ['a run that is not now keeps the lease',next('NotServingNow','Done')],['a changed base keeps the lease',next('BaseChanged','Done')],['no image keeps the lease',next('NoImage','Done')],['no backup keeps the lease',next('NoBackup','Done')],
 ['a refused template keeps the lease',fallback('TemplateGate','Failed')],['a changed base is released',d=>{R(d).ReleaseChoice.Choices[1].Next='ReadImages'}],['pending settings keep the lease',next('SettingsPending','Done')],['the settings alone are pending too',text('ReleaseChoice',' or $request.imageSha=$liveSha','')],
 ['the template image is registered',text('BuildRelease','$merge([$, {\'Image\':$image}])','$')],['the template family is registered',text('BuildRelease',"{'Family':'ec-portfolio-demo-api',","{")],
 ['only the known settings are registered',text('BuildRelease','$sift($t, function($v,$k){',"$sift($t, function($v,$k){$k in ['ContainerDefinitions','NetworkMode','ExecutionRoleArn','RequiresCompatibilities','Volumes','PlacementConstraints'] and ")],
 ['a read-only field is registered',text('BuildRelease','\\"RegisteredBy\\",','')],
 ['the order of the variables matters',text('BuildRelease','^(Name)','')],['the image of the API is a setting',text('BuildRelease',"Name='api' ? '' : Image",'Image')],['no image is a setting',text('BuildRelease',"Name='api' ? '' : Image","''")],
 ['only the new image is looked up',text('ReadImages','[$request.imageSha, $liveSha]','[$request.imageSha]')],['only the old image is looked up',text('ReadImages','[$request.imageSha, $liveSha]','[$liveSha]')],['a missing image is a failure',d=>{R(d).ReadImages.Catch.shift()}],['a missing image is looked up again',d=>{R(d).ReadImages.Retry.shift()}],
 ['the backup is not asked for',next('RecordBackup','NoBackup')],['the restore point is not reported',text('RecordBackup','$db.LatestRestorableTime',"''")],['an older restore point is enough',text('BackupGate','<=900000','<=1200000')],['a restore point must be younger',text('BackupGate','<=900000','<=600000')],
 ['the live revision is deployed',text('Deploy','$tdArn','$previousTd')],['a refused update is not taken back',caught('Deploy','Failure')],['no time limit',d=>{delete R(d).Deploy.Assign}],['a shorter time limit',text('Deploy','240000','100000')],['a longer time limit',text('Deploy','240000','400000')],
 ['a new image that fails is kept',d=>{R(d).ReleaseState.Choices[1].Next='Failure'}],['one failed start is enough',text('ReleaseState','.FailedTasks>=2','.FailedTasks>=1')],['failed starts are not counted',text('ReleaseState','.FailedTasks>=2','.FailedTasks>=99')],
 ['failed starts of any revision count',d=>{const c=R(d).ReleaseState.Choices[1],a="$service.Deployments[Status='PRIMARY'][0].TaskDefinition=$tdArn and ";if(!c.Condition.includes(a))throw Error('Mutant text absent');c.Condition=c.Condition.replace(a,'')}],
 ['a lost Spot host is watched to the end',d=>{R(d).ReleaseState.Choices.shift()}],['a lost Spot host keeps the new image',d=>{R(d).ReleaseState.Choices[0].Next='RolledBackSpotLost'}],['a lost Spot host is waited for',d=>{R(d).ReleaseState.Choices[0].Next='Rollback'}],
 ['a failed smoke is a release',d=>{R(d).ReleaseSmokeChoice.Default='Released'}],['a failed smoke ends the watch',fallback('ReleaseSmokeChoice','Rollback')],['a smoke without a limit',text('ReleaseSmokeChoice','$polls<10','true')],
 ...['ReleaseReadGroup','ReleaseReadService','ReleaseSmoke','ReleaseSmokeRead','FenceReleaseSmoke'].map(n=>['a failed check is not taken back: '+n,caught(n,'Failure')]),
 ['the new image is set again',text('Rollback','$previousTd','$tdArn')],['going back is tried once',d=>{delete R(d).Rollback.Retry}],['going back has the old time limit',text('Rollback','$millis()+240000','$deadline')],['a failed rollback is called a rollback',d=>{R(d).RollbackState.Choices[1].Next='RolledBack'}],
 ['the previous revision is not checked',next('RollbackWait','RolledBack')],['a rollback is a success',d=>{R(d).EndChoice.Choices[0].Next='Done'}],['a failed rollback has another name',d=>{R(d).EndChoice.Choices.splice(1,1)}],['a rollback without a record is a failure',caught('AttestRollback','Failure')],['the rollback is not recorded',next('RolledBack','Release')],['the lost Spot host is recorded as ready',next('RolledBackSpotLost','AttestRollback')],
 ['the release is not recorded',next('Released','ReadDesired')],['the parameter is not written',fallback('DesiredChoice','Release')],['the parameter gets the previous image',text('SetDesired','$liveSha','$previousSha')],['a release that is not recorded is taken back',caught('AttestRelease','Rollback')],
 ['a live image is not checked',next('AlreadyLive','AttestRelease')],['a live image is not recorded',next('LiveSmoke','Release')],['a live image is replaced',d=>{R(d).ReleaseChoice.Choices.shift()}],
 ['a lease is kept at the end',next('Failure','Failed')],['the result has no image',d=>{delete R(d).Done.Output.imageSha}],['the previous image is not reported',text('Done','$previousSha',"''")],
 ['origin-guard: every dispatch ends quietly',d=>{const c=d.guard.States.BootstrapBusy.Choices.at(-1);if(!c.Condition.includes("$dispatch='refresh'"))throw Error('Mutant text absent');c.Condition='{% true %}'}],
 ['origin-guard: it does not wait for the lease',d=>{d.guard.States.BootstrapBusy.Choices.unshift(d.guard.States.BootstrapBusy.Choices.pop())}],
 ['origin-guard: an unread lease is a release',d=>{d.guard.States.ReadBusyLease.Catch[0].Next='ReleaseInProgress'}],
 ['origin-guard: any lease is a release',d=>{d.guard.States.BusyLeaseChoice.Default='ReleaseInProgress'}],
];
class Killed extends Error{}
async function killer(edit){const docs={release:releaseDoc(),guard:readDoc('origin-guard')};edit(docs);let by='';
 try{await apiReleaseTests(async(label,fn)=>{try{await fn()}catch(e){if(e.code!=='ERR_ASSERTION')throw e;by=label;throw new Killed()}},docs)}catch(e){if(!(e instanceof Killed))throw e}
 return by}
export async function apiReleaseMutants(log=()=>{}){
 if(await killer(()=>{}))throw Error('The unchanged definitions fail their own tests');
 const survivors=[];let killed=0,repeated=0;
 for(const[label,edit]of[...conditionMutants(),...EDGES]){const by=await killer(edit);log(label+' => '+(by||'SURVIVED'));if(by)killed++;else if(REPEATED.includes(label))repeated++;else survivors.push(label)}
 if(repeated!==REPEATED.length)throw Error('REPEATED names a mutant that is absent or killed');
 if(survivors.length)throw Error('Surviving api-release mutants:\n'+survivors.join('\n'));
 return killed;
}
if(process.argv[1]===fileURLToPath(import.meta.url))console.log('RESULT: api-release MUTATION PASS killed='+await apiReleaseMutants(process.argv.includes('--verbose')?console.log:undefined)+' '+path.basename(import.meta.url));
