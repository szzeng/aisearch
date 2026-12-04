"""Exercise candidate group selection and batch confirmation with the real UI script."""
import re
import shutil
import subprocess
from pathlib import Path


def test_candidate_batch_confirmation():
    root = Path(__file__).resolve().parents[2]
    source = (root / "tests/unit/test_person_loaded_pages_ui.py").read_text(encoding="utf-8")
    harness = source.split('    script = r"""', 1)[1].split("const ids=()", 1)[0]
    harness = harness.replace("return ok(page(groupFaces.get(id),u.searchParams,'faces',2));", "return ok({...page(groupFaces.get(id),u.searchParams,'faces',2),group_key:'candidate:'+id});")
    harness = harness.replace("state,loadPeople,loadInbox,", "state,selectInboxCandidateGroup,renderInboxGroup,renderInboxFace,selectInboxRange,renderFaceManagement,confirmSelectedCandidateGroup,inboxSelectedFaceGroups,inboxFaceSnapshots,loadPeople,loadInbox,")
    scenario = r"""
(async()=>{
 ui.boot();await flush();ui.state.libraryView='faces';ui.state.organize=true;
 context.window.confirm=()=>{throw Error('selection must not confirm');}; groupFaces.get(11)[1].control_revision=7; await ui.selectInboxCandidateGroup('candidate:11','all',false,'Alice');
 assert.equal(ui.state.selectedInboxFaces.size,5);assert(get('inbox-confirm-candidate').textContent.endsWith('Alice\uFF085\uFF09'));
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
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run([shutil.which("node"), "-e", harness + scenario], cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
