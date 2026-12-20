"""Person album refresh uses an effective display avatar after a face write."""
import shutil
import subprocess
from pathlib import Path


def test_face_write_refresh_uses_effective_album_summary() -> None:
    node = shutil.which("node")
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('src/photo_search/web/persons-albums.js','utf8');
const code=source.slice(source.indexOf('  function applyAlbumPerson('),source.indexOf('  function refreshAfterRename('));
// Evaluate the actual refresh functions without the unrelated code between them.
const first=code.slice(0,code.indexOf('  function refreshAlbumPerson('));
const last=code.slice(code.indexOf('  async function refreshAfterWrite('));
let reply, reads=[], heading=[], reloads=0, gate=null, errors=[], failRead=false;
const state={person:{person_id:7,revision:1,name:'A',asset_count:2,avatar_face_id:'old',thumbnail_url:'/old'},albumViewSeq:1,editSeq:0,choiceSeq:0};
const controls={'edit':{open:false},'photo-query':{value:'query'}};
const ctx={state,Number,window:{},$:id=>controls[id],notifyPeopleChanged(){},message(text){errors.push(text)},errorText(){return '读取失败'},albumHeading(){heading.push({...state.person})},
 refreshPeopleViews:async()=>({hiddenRefreshed:true}),api:async path=>{reads.push(path);if(failRead)throw Error('offline');return gate ? await gate : reply},loadPhotos(){reloads++}};
vm.createContext(ctx);vm.runInContext(first+last,ctx);
(async()=>{
 reply={person:{person_id:7,revision:2,name:'A',asset_count:1,avatar_face_id:'new',thumbnail_url:'/new'}};
 await ctx.refreshAfterWrite({changed:true},'saved');
 assert.deepEqual(reads,['/persons/7/photos?limit=1']);assert.equal(state.person.thumbnail_url,'/new');assert.equal(state.person.asset_count,1);
 assert.equal(heading.at(-1).avatar_face_id,'new');assert.equal(reloads,1);
 reply={person:{person_id:7,revision:3,name:'A',asset_count:0,avatar_face_id:null,thumbnail_url:null}};
 await ctx.refreshAfterWrite({changed:true},'saved');assert.equal(state.person.thumbnail_url,null);assert.equal(state.person.asset_count,0);
 reply={person:{person_id:7,revision:2,name:'old',asset_count:1,avatar_face_id:'old',thumbnail_url:'/old'}};
 const beforeStale=reloads;
 await ctx.refreshAfterWrite({changed:true},'saved');assert.equal(state.person.revision,3,'older summary cannot roll back state');
 assert.equal(reloads,beforeStale+1,'a stale summary must not prevent the post-write photo refresh');
 let release;gate=new Promise(resolve=>{release=resolve});
 const pending=ctx.refreshAfterWrite({changed:true},'saved');await Promise.resolve();await Promise.resolve();
 state.albumViewSeq++;state.person={person_id:8,revision:1,name:'B',thumbnail_url:'/b'};
 release({person:{person_id:7,revision:4,name:'A',thumbnail_url:'/new'}});await pending;
 assert.equal(state.person.person_id,8,'late refresh cannot replace a different album');
 gate=null;state.person={person_id:7,revision:9,thumbnail_url:'/old'};
 reply={person:{person_id:9,revision:1,name:'merged',thumbnail_url:'/merged'}};
 await ctx.refreshAfterWrite({changed:true},'saved');assert.equal(state.person.person_id,9,'merged person uses the canonical album');
 assert.equal(state.person.thumbnail_url,'/merged');
 failRead=true;await ctx.refreshAfterWrite({changed:true},'saved');
 assert.equal(state.person.thumbnail_url,'/merged','failed read preserves the displayed album');
 assert.match(errors.at(-1),/返回人物列表后重新打开/);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    result = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0, result.stderr
