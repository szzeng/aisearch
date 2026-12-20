"""Exercise candidate group selection and batch confirmation with the real UI script."""
import shutil
import subprocess
from pathlib import Path


def test_candidate_batch_confirmation():
    root = Path(__file__).resolve().parents[2]
    source = (root / "tests/unit/test_person_loaded_pages_ui.py").read_text(encoding="utf-8")
    harness = source.split('    script = r"""', 1)[1].split("const ids=()", 1)[0]
    harness = harness.replace("  if(url.includes('/faces/inbox/groups/candidate%3A')){", "  if(url.includes('/faces/inbox/groups/candidate%3A') && u.pathname.endsWith('/selection')){const id=Number(decodeURIComponent(u.pathname).split('candidate:')[1].split('/')[0]);const faces=groupFaces.get(id);return ok({group_key:'candidate:'+id,overflow:faces.length>500,faces:faces.length>500?[]:faces});}\n  if(url.includes('/faces/inbox/groups/candidate%3A')){")
    harness = harness.replace("state,loadLibraryView,loadPeople,loadInbox,", "state,selectInboxCandidateGroup,confirmSuggestion,renderInboxGroup,renderInboxFace,selectInboxRange,renderFaceManagement,confirmSelectedCandidateGroup,inboxSelectedFaceGroups,inboxFaceSnapshots,loadLibraryView,loadPeople,loadInbox,")
    scenario = r"""
(async()=>{
 ui.boot();await flush();ui.state.libraryView='faces';ui.state.organize=true;
 // One in-flight request; clearing selection prevents its late result from applying.
 let savedFetch=context.fetch, finishSelection, selectionReads=0;
 context.fetch=async(url,options)=>{if(url.includes('/selection')){selectionReads++;return await new Promise(resolve=>{finishSelection=()=>resolve({ok:true,status:200,json:async()=>({group_key:'candidate:11',overflow:false,faces:groupFaces.get(11)})});});}return savedFetch(url,options);};
 ui.state.inboxBatchMode=true;ui.renderFaceManagement();
 const pending=ui.selectInboxCandidateGroup('candidate:11','all',false,'Alice');
 await ui.selectInboxCandidateGroup('candidate:11','all',false,'Alice');assert.equal(selectionReads,1);
 const pendingHost=get('inbox-cards');pendingHost.replaceChildren();ui.renderInboxFace(pendingHost,groupFaces.get(22)[0],false,null);
 const pendingCard=pendingHost.children[0];pendingCard.fire('click',{target:pendingCard,currentTarget:pendingCard,shiftKey:true,preventDefault(){},stopPropagation(){}});
 pendingCard.selectionButton.checked=true;pendingCard.selectionButton.fire('change');assert.equal(ui.state.selectedInboxFaces.size,0);
 await get('inbox-clear').fire('click');finishSelection();await pending;assert.equal(ui.state.selectedInboxFaces.size,0);
 context.fetch=savedFetch;ui.state.inboxBatchMode=false;ui.renderFaceManagement();
 context.window.confirm=()=>{throw Error('selection must not confirm');}; groupFaces.get(11)[1].control_revision=7; await ui.selectInboxCandidateGroup('candidate:11','all',false,'Alice');
 assert.equal(ui.state.selectedInboxFaces.size,5);assert(get('inbox-confirm-candidate').textContent.endsWith('Alice\uFF085\uFF09'));
 // Failure, navigation and exceeding the total limit all preserve prior selection.
 const selectedBefore=[...ui.state.selectedInboxFaces].sort();savedFetch=context.fetch;
 context.fetch=async(url,options)=>url.includes('/selection')?{ok:false,status:503,json:async()=>({code:'TEMPORARY'})}:savedFetch(url,options);
 await ui.selectInboxCandidateGroup('candidate:22','all',false,'Bob');assert.deepEqual([...ui.state.selectedInboxFaces].sort(),selectedBefore);
 context.fetch=async(url,options)=>url.includes('/selection')?await new Promise(resolve=>{finishSelection=()=>resolve({ok:true,status:200,json:async()=>({group_key:'candidate:22',overflow:false,faces:groupFaces.get(22)})});}):savedFetch(url,options);
 const leaving=ui.selectInboxCandidateGroup('candidate:22','all',false,'Bob');ui.state.albumViewSeq=(ui.state.albumViewSeq||0)+1;finishSelection();await leaving;
 assert.deepEqual([...ui.state.selectedInboxFaces].sort(),selectedBefore);
 const filtering=ui.selectInboxCandidateGroup('candidate:22','all',false,'Bob');ui.state.inboxFilterSeq++;finishSelection();await filtering;
 assert.deepEqual([...ui.state.selectedInboxFaces].sort(),selectedBefore);context.fetch=savedFetch;
 groupFaces.set(44,Array.from({length:500},(_,i)=>({face_id:(20000+i).toString(16).padStart(64,'0'),control_revision:0})));
 await ui.selectInboxCandidateGroup('candidate:44','all',false,'Other');assert.deepEqual([...ui.state.selectedInboxFaces].sort(),selectedBefore);
 // Creation keeps the selection locked until its network result is known.
 ui.state.collectionListLoaded=true;ui.state.collectionListDirty=false;ui.state.collectionListCursor=null;get('inbox-collection-choice').value='';
 context.window.prompt=()=> 'new collection';let finishCreate;
 context.fetch=async(url,options)=>url==='/api/v1/persons/collections'&&options?.method==='POST'
   ?await new Promise(resolve=>{finishCreate=()=>resolve({ok:false,status:503,json:async()=>({code:'TEMPORARY'})});})
   :savedFetch(url,options);
 const creating=ui.addSelectionToCollection(true);await flush();assert(finishCreate);assert(ui.state.faceVisibilityBusy);
 await ui.selectInboxCandidateGroup('candidate:22','all',false,'Bob');await get('inbox-clear').fire('click');
 get('inbox-kind').value='suggested';get('inbox-kind').fire('change');assert.equal(get('inbox-kind').value,'all');
 get('quality-toggle').checked=!get('quality-toggle').checked;get('quality-toggle').fire('change');
 assert.deepEqual([...ui.state.selectedInboxFaces].sort(),selectedBefore);finishCreate();await creating;
 assert.equal(ui.state.faceVisibilityBusy,false);assert.deepEqual([...ui.state.selectedInboxFaces].sort(),selectedBefore);context.fetch=savedFetch;
 const id=[...ui.state.selectedInboxFaces][0];ui.state.selectedInboxFaces.delete(id);ui.inboxSelectedFaceGroups.delete(id);ui.inboxFaceSnapshots.delete(id);ui.renderFaceManagement();
 assert(get('inbox-confirm-candidate').textContent.endsWith('Alice\uFF084\uFF09'));
 const other=groupFaces.get(22)[0];ui.state.selectedInboxFaces.add(other.face_id);ui.inboxFaceSnapshots.set(other.face_id,other);ui.inboxSelectedFaceGroups.set(other.face_id,{group_key:'candidate:22',person_id:22,candidate_name:'李四'});ui.renderFaceManagement();assert(get('inbox-confirm-candidate').hidden);
 ui.inboxSelectedFaceGroups.delete(other.face_id);ui.renderFaceManagement();assert(get('inbox-confirm-candidate').hidden);
 ui.state.selectedInboxFaces.delete(other.face_id);ui.inboxFaceSnapshots.delete(other.face_id);ui.renderFaceManagement();assert(!get('inbox-confirm-candidate').hidden);
 let before=calls.length;context.window.confirm=()=>false;await ui.confirmSelectedCandidateGroup();assert.equal(calls.length,before);
 context.window.confirm=()=>true;await ui.confirmSelectedCandidateGroup();
 const writes=calls.filter(c=>c.url.endsWith('/face-assignments/batch'));assert.equal(writes.length,1);const body=JSON.parse(writes[0].options.body);assert.equal(body.items.length,4);assert(body.items.every(x=>x.action==='assign'&&x.target_person_id===11&&x.expected_revision===groupFaces.get(11).find(f=>f.face_id===x.face_id).control_revision));assert.equal(ui.state.selectedInboxFaces.size,0);assert.equal(ui.inboxSelectedFaceGroups.size,0);
 // Each card contributes its own group, even across a Shift range.
 const root=get('inbox-cards');root.replaceChildren();root.parentNode=null;
 const d1=new Element('details'),d2=new Element('details');d1.open=d2.open=true;d1.groupKey='candidate:11';d1.candidateName='Alice';d2.groupKey='candidate:22';d2.candidateName='Bob';root.append(d1,d2);d1.parentNode=d2.parentNode=root;
 ui.renderInboxFace(d1,groupFaces.get(11)[0],false,d1);ui.renderInboxFace(d2,groupFaces.get(22)[0],false,d2);
 const c1=d1.children[0],c2=d2.children[0];c1.parentNode=d1;c2.parentNode=d2;
 c1.selectionButton.checked=true;c1.selectionButton.fire('change');assert(!get('inbox-confirm-candidate').hidden);
 assert(ui.selectInboxRange(c2,{shiftKey:true}));assert(get('inbox-confirm-candidate').hidden);
 c2.selectionButton.checked=false;c2.selectionButton.fire('change');assert(!get('inbox-confirm-candidate').hidden);
 // Unknown write retains exactly the same request and selection until retry.
 let originalFetch=context.fetch, first=true;
 context.fetch=async(url,options)=>{if(url.endsWith('/face-assignments/batch')&&first){first=false;calls.push({url,options});return {ok:false,status:503,json:async()=>({code:'TEMPORARY'})};}return originalFetch(url,options);};
 await ui.confirmSelectedCandidateGroup();assert(ui.state.pendingWrite);assert.equal(ui.state.selectedInboxFaces.size,1);assert(get('inbox-confirm-candidate').hidden);
 const failed=calls.filter(c=>c.url.endsWith('/face-assignments/batch')).at(-1);await get('write-retry').fire('click');
 const retried=calls.filter(c=>c.url.endsWith('/face-assignments/batch')).at(-1);assert.equal(failed.options.body,retried.options.body);assert.equal(ui.state.pendingWrite,null);assert.equal(ui.state.selectedInboxFaces.size,0);
 groupFaces.set(33,Array.from({length:501},(_,i)=>({face_id:(10000+i).toString(16).padStart(64,'0'),control_revision:0})));
 await ui.selectInboxCandidateGroup('candidate:33','all',false,'Large');assert.equal(ui.state.selectedInboxFaces.size,0);assert.equal(ui.inboxSelectedFaceGroups.size,0);
 // A lost single-face response is retried with the same idempotency key.
 ui.state.inboxBatchMode=false;const singleRoot=get('inbox-cards');singleRoot.replaceChildren();
 const face=groupFaces.get(11)[0];ui.renderInboxFace(singleRoot,face,false,null);const card=singleRoot.children[0];
 const priorFetch=context.fetch;let lose=true;
 context.fetch=async(url,options)=>{if(url.endsWith('/assignment')&&lose){lose=false;calls.push({url,options});throw Error('connection lost');}return priorFetch(url,options);};
 await ui.confirmSuggestion(face,{person_id:11,name:'Alice'},card,null);assert(ui.state.pendingWrite);
 const firstSingle=calls.filter(c=>c.url.endsWith('/assignment')).at(-1);await get('write-retry').fire('click');
 const secondSingle=calls.filter(c=>c.url.endsWith('/assignment')).at(-1);assert.equal(firstSingle.options.body,secondSingle.options.body);assert.equal(ui.state.pendingWrite,null);
 // HTTP 200 with a truncated response body is also an unknown write outcome.
 singleRoot.replaceChildren();const secondFace=groupFaces.get(11)[1];ui.renderInboxFace(singleRoot,secondFace,false,null);const secondCard=singleRoot.children[0];
 let corrupt=true;context.fetch=async(url,options)=>{if(url.endsWith('/assignment')&&corrupt){corrupt=false;calls.push({url,options});return {ok:true,status:200,json:async()=>{throw Error('truncated');}};}return priorFetch(url,options);};
 await ui.confirmSuggestion(secondFace,{person_id:11,name:'Alice'},secondCard,null);assert(ui.state.pendingWrite);
 const corruptWrite=calls.filter(c=>c.url.endsWith('/assignment')).at(-1);await get('write-retry').fire('click');
 const verifiedWrite=calls.filter(c=>c.url.endsWith('/assignment')).at(-1);assert.equal(corruptWrite.options.body,verifiedWrite.options.body);assert.equal(ui.state.pendingWrite,null);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run([shutil.which("node"), "-e", harness + scenario], cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
