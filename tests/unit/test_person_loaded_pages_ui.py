"""Actual JS regression for retained pages, fresh cursors and library return position."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


def test_people_and_inbox_refresh_preserve_loaded_extent_and_position(tmp_path) -> None:
    node = shutil.which("node")
    assert node, "Node is required for the personal-page behavior check"
    web = Path(__file__).resolve().parents[2] / "src/photo_search/web"
    page = web / "persons.html"
    assert re.search(r'persons-albums\.js\?v=[^"\'&#]+', page.read_text(encoding="utf-8"))
    assert (web / "persons-albums.js").read_text(encoding="utf-8").strip()
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class HTMLCollectionMock extends Array { static get [Symbol.species](){return Array;} constructor(...items){super(...items);this.find=undefined;this.some=undefined;} }
class Element {
 constructor(tag){this.tag=tag;this.tagName=String(tag).toUpperCase();this.children=new HTMLCollectionMock();this.value='';this.text='';this.hidden=false;this.disabled=false;
  this.events={};this.attributes={};this.dataset={};this.open=false;this.classList={add(){}};}
 set textContent(v){this.text=String(v);this.children=new HTMLCollectionMock();}get textContent(){return this.text+this.children.map(c=>c.textContent).join('');}
 append(...items){items.forEach(c=>{if(c.parent)c.parent.children=c.parent.children.filter(x=>x!==c);c.parent=this;this.children.push(c);});}
 prepend(...items){items.reverse().forEach(c=>{if(c.parent)c.parent.children=c.parent.children.filter(x=>x!==c);c.parent=this;this.children.unshift(c);});}
 replaceChildren(...items){this.children.forEach(c=>c.parent=null);this.children=new HTMLCollectionMock();this.text='';this.append(...items);}
 replaceChild(next,old){const index=this.children.indexOf(old);if(index<0)throw Error('missing child');old.parent=null;if(next.parent)next.parent.children=next.parent.children.filter(x=>x!==next);next.parent=this;this.children[index]=next;return old;}
 remove(){if(this.parent)this.parent.children=this.parent.children.filter(x=>x!==this);this.parent=null;}
 setAttribute(k,v){this.attributes[k]=v;}removeAttribute(k){delete this.attributes[k];}
 addEventListener(n,fn){const prior=this.events[n];this.events[n]=prior?event=>{prior(event);return fn(event);}:fn;}removeEventListener(n){delete this.events[n];}fire(n,event={target:this,currentTarget:this,preventDefault(){},stopPropagation(){}}){return this.events[n]?.(event);}
 querySelector(s){return Array.from(this.children).find(c=>String(c.className||'').split(' ').includes(s.slice(1)));}
 querySelectorAll(){return [];}focus(options){this.focusOptions=options;}
 showModal(){this.open=true;}close(){this.open=false;}
 getBoundingClientRect(){const index=this.parent?.children.indexOf(this)||0;
  const top=(this.parent===get('inbox-cards')?1800:this.parent===get('collections')?collectionOffset:0)+index*100-context.window.scrollY;return {top,bottom:top+100};}
}
// Model browser replacement/move semantics, including avatar reuse.
if (!Element.prototype.replaceChild) Element.prototype.replaceChild=function(next,old){const i=this.children.indexOf(old);assert(i>=0);this.children[i]=next;next.parentNode=this;return old;};
if (!Element.prototype.remove) Element.prototype.remove=function(){if(this.parentNode){this.parentNode.children=this.parentNode.children.filter(x=>x!==this);this.parentNode=null;}};
const elements=new Map(),get=id=>{if(!id.startsWith('pa-'))id='pa-'+id;if(!elements.has(id))elements.set(id,new Element('div'));return elements.get(id);};
let collectionOffset=0;
const calls=[];let revision=1,memberRevision=1,memberGate=null,memberActive=0,maxMemberActive=0,memberInitialFail=false,uuid=0,failSecond=false,delayed=null,summaryGate=null,releaseSummary=null,inboxGate=null,firstInboxGate=null,groupGate=null,failGroup=false,failInboxFirst=false,failInboxSecond=false,photoFixture=false;
const photos=Array.from({length:125},(_,i)=>({asset_id:5000+i,taken_time:null}));
const collections=Array.from({length:45},(_,i)=>({collection_id:i+1,name:'合集'+i,member_count:1,photo_count:2,instance_token:'token'+i}));
let people=[1,2,3,4].map(id=>{const face=(id).toString(16).padStart(64,'0');return {person_id:id,name:null,revision:1,asset_count:5,avatar_face_id:face,thumbnail_url:`/api/v1/faces/${face}/thumbnail`};});
const collectionMembers=Array.from({length:85},(_,i)=>({person_id:1000+i,name:'成员'+i,revision:1,asset_count:2,thumbnail_url:null}));
let groups=[11,22,33,44];const groupFaces=new Map(groups.map(id=>[id,Array.from({length:5},(_,i)=>({
 face_id:(id*10+i).toString(16).padStart(64,'0'),asset_id:id*10+i,control_revision:0,thumbnail_url:null,
 organization_reason:'NEAR_TIE',suggestions:[{person_id:id,name:'候选'+id}]}))]));
const ok=v=>({ok:true,json:async()=>v}),flush=()=>new Promise(setImmediate);
function page(items,params,key,cap=1){let index=0;
 if(params.has('cursor')){const [v,n]=params.get('cursor').split(':');assert.equal(Number(v),revision,'never reuse pre-write cursors');index=Number(n);}
 if(params.has('before_cursor')){const [v,n]=params.get('before_cursor').split(':');assert.equal(Number(v),revision);index=Math.max(0,Number(n)-cap);}
 if(params.has('anchor')){const raw=params.get('anchor');const anchors=raw.startsWith('[')?JSON.parse(raw):[raw];const found=anchors.map(anchor=>items.findIndex(item=>(item.group_key||item.face_id)===anchor)).find(index=>index>=0);if(found!==undefined)index=found;}
 const has_more=index+cap<items.length;return {[key]:items.slice(index,index+cap),total:items.length,has_more,
  previous_cursor:index?revision+':'+index:null,next_cursor:has_more?revision+':'+(index+cap):null};}
const context={URLSearchParams,URL,AbortController,crypto:{randomUUID:()=>String(++uuid)},setTimeout:()=>1,clearTimeout(){},
 window:{listeners:{},AIPhotoTime:{showCachedVersion:()=>false,versionLabel:()=>"test",format:value=>String(value||"")},scrollY:0,scrollBy(x,y){this.scrollY+=y;},scrollTo(x,y){this.scrollY=y;},addEventListener(type,fn){(this.listeners[type] ||= []).push(fn);},removeEventListener(){},confirm:()=>true,
  location:{href:'http://local/persons',search:''},localStorage:{getItem:()=>null,setItem(){}}},
 document:{readyState:'loading',cookie:'ps_csrf=test',addEventListener(){},getElementById:get,createElement:t=>new Element(t)},
 fetch:async(url,options={})=>{calls.push({url,options});const u=new URL(url,'http://local');
  if(url.endsWith('/assignment')){const id=url.split('/')[4];groupFaces.set(33,groupFaces.get(33).filter(f=>f.face_id!==id));revision++;
   return ok({changed:true,operation_id:'confirmed',operation_revision:1});}
  if(url.includes('/persons/browse?')){
   if(delayed&&!u.searchParams.has('q'))return delayed;
   if(failSecond&&u.searchParams.has('cursor'))return {ok:false,status:503,json:async()=>({code:'TEMPORARY'})};
   if(delayed&&u.searchParams.get('q')==='slow')return delayed;
   return ok(page(u.searchParams.get('q')?people.slice(0,1):people,u.searchParams,'persons'));
  }
  if(url.includes('/faces/inbox/groups/candidate%3A')){
   if(failGroup)return {ok:false,status:503,json:async()=>({code:'TEMPORARY'})};
   const id=Number(decodeURIComponent(u.pathname).split('candidate:')[1]);const response=ok(page(groupFaces.get(id),u.searchParams,'faces',2));return groupGate?groupGate.then(()=>response):response;
  }
  if(url.includes('/faces/inbox/groups?')){if(failInboxFirst&&!u.searchParams.has('cursor'))return {ok:false,status:503,json:async()=>({code:'TEMPORARY'})};if(failInboxSecond&&u.searchParams.has('cursor'))return {ok:false,status:503,json:async()=>({code:'TEMPORARY'})};const response=ok(page(groups.map(id=>({type:'candidate_group',group_key:'candidate:'+id,
   candidate_name:'候选'+id,photo_count:groupFaces.get(id).length,face:groupFaces.get(id)[0]})),u.searchParams,'cards'));
   return firstInboxGate&&!u.searchParams.has('cursor')?firstInboxGate.then(()=>response):inboxGate&&u.searchParams.has('cursor')?inboxGate.then(()=>response):response;}
  if(url.includes('/faces/inbox/summary?'))return summaryGate||ok({total:20,reasons:{},held:0});
  if(url.includes('/persons/collections/')&&url.endsWith('/members'))return ok({changed:1});
  if(url.includes('/faces/inbox?'))return ok(page(groupFaces.get(22),u.searchParams,'faces',2));
  if(url.includes('/persons/collections?')){const index=Number(u.searchParams.get('cursor')||0),items=collections.slice(index,index+40),next=index+40<collections.length?String(index+40):null;return ok({collections:items,has_more:!!next,next_cursor:next});}
  if(url.includes('/persons/collections/7/')&&url.includes('/people?')){if(memberInitialFail&&!u.searchParams.has('cursor')){memberInitialFail=false;return {ok:false,status:503,json:async()=>({code:'TEMPORARY'})};}const index=Number(u.searchParams.get('cursor')||0),items=collectionMembers.slice(index,index+40),next=index+40<collectionMembers.length?String(index+40):null;const response=ok({collection:{collection_id:7,instance_token:'a'.repeat(32),revision:memberRevision},people:items,has_more:!!next,next_cursor:next});if(memberGate){memberActive++;maxMemberActive=Math.max(maxMemberActive,memberActive);return memberGate.then(value=>{memberActive--;return value||response;});}return response;}
  if(url==='/api/v1/persons/3')return ok({...people[0],person_id:3,name:'已命名'});
  if(url.includes('/persons/3/photos?')){if(!photoFixture)return ok({assets:[],has_more:false});const start=Number(u.searchParams.get('cursor')||0),limit=Number(u.searchParams.get('limit')||60),items=photos.slice(start,start+limit),next=start+limit<photos.length?String(start+limit):null;return ok({assets:items,has_more:!!next,next_cursor:next});}
  return ok({faces:[],cards:[],has_more:false});
 }};
let code=fs.readFileSync('src/photo_search/web/persons-albums.js','utf8');
context.document.createElementNS ||= (_ns,tag)=>new Element(tag);
Element.prototype.appendChild ||= function(child){this.append(child);return child;};
vm.createContext(context);vm.runInContext(fs.readFileSync('src/photo_search/web/scroll-pager.js','utf8'),context);
code=code.replace('  if (document.readyState === "loading")','  globalThis.ui={state,loadLibraryView,loadPeople,loadInbox,loadInboxSummary,loadCollections,loadCollectionPeople,ensureAllCollectionsLoaded,refreshPeopleViews,refreshChangedPeople,refreshAfterWrite,backToLibrary,setView,renderPeopleManagement,addSelectionToCollection,openCollection,loadPhotos,loadDetailBatch,boot,reconcilePeopleCards,collectionFaceCard};\n  if (document.readyState === "loading")');
if (!context.window) context.window={location:{search:"",hash:"",href:"http://local/persons"},scrollY:0,addEventListener(){},localStorage:{getItem(){return null;},setItem(){}}};
vm.runInContext(code,context);const ui=context.ui;
const ids=()=>get('cards').children.map(c=>c.personId),keys=()=>get('inbox-cards').children.map(c=>c.groupKey);
(async()=>{
 ui.boot();await flush();
 assert(!calls.some(c=>c.url.includes('/persons/collections')),'collapsed collections do not load on entry');
 assert(!calls.some(c=>c.url.includes('/faces/source-detail-preview')||c.url==='/api/v1/sources'),'unused rematch preview and source list are deferred');
 assert(calls.find(c=>c.url.includes('/persons/browse?')).url.includes('sort=photos_recent_desc'));
 // This loader-level fixture exercises both retained datasets together; the native
 // mutually exclusive navigation is covered by the navigation workflow scenario.
 ui.state.libraryNavigationReady=false;ui.state.libraryView='unnamed';ui.state.organize=true;
 await ui.loadPeople(false);await ui.loadDetailBatch(false);await flush();
 assert(calls.some(c=>c.url.includes('/faces/source-detail-batches/active')),'current active rematch status remains visible');
 summaryGate=new Promise(resolve=>{releaseSummary=resolve;});
 await ui.loadInbox(false);
 assert(get('inbox-cards').children.length>0,'candidate cards render while summary is still pending');
 assert.equal(get('inbox-note').textContent,'统计中……');
 releaseSummary({ok:false,status:503,json:async()=>({code:'TEMPORARY'})});await flush();await flush();
 assert.equal(get('inbox-note').textContent,'统计暂不可用。');
 assert(get('inbox-cards').children.length>0,'summary failure preserves loaded candidate cards');
 summaryGate=null;
 const collectionCalls=calls.filter(c=>c.url.includes('/persons/collections')).length;
 assert(await ui.ensureAllCollectionsLoaded());
 assert.equal(calls.filter(c=>c.url.includes('/persons/collections')).length-collectionCalls,2,'batch chooser loads every collection page on demand');
 assert.equal(get('collection-choice').children.length,46);
 ui.state.selectedPeople.add(1);ui.state.batchMode=true;ui.renderPeopleManagement();get('collection-choice').value='1';
 await ui.addSelectionToCollection();
 assert(calls.some(c=>c.url.includes('/persons/collections/1/token0/members')),'batch add remains connected to the selected collection after lazy loading');
 ui.state.batchMode=false;ui.renderPeopleManagement();
 ui.state.organize=true;get('inbox-kind').value='all';
 await ui.loadPeople(false);await ui.loadPeople(true);await ui.loadPeople(true);
 await ui.loadInbox(false);const previousInboxSignal=ui.state.inboxReadController.signal;await ui.loadInbox(true);
 assert(previousInboxSignal.aborted,"superseded inbox read is aborted");await ui.loadInbox(true);
 assert.deepEqual(ids(),[1,2,3]);assert.equal(ui.state.peoplePages,3);assert.equal(ui.state.inboxPages,3);
 let releaseInbox;inboxGate=new Promise(resolve=>{releaseInbox=resolve;});
 const summaryBefore=calls.filter(c=>c.url.includes('/faces/inbox/summary?')).length;
 const batchBefore=calls.filter(c=>c.url.includes('/faces/source-detail-batches/active')).length;
 ui.state.libraryView='faces';const restoring=ui.loadLibraryView();await flush();await flush();
 assert.equal(get('inbox-cards').children.length,1,'first restored page is usable before later pages return');
 assert(calls.filter(c=>c.url.includes('/faces/inbox/summary?')).length>summaryBefore,'summary starts after the first restored page');
 assert(calls.filter(c=>c.url.includes('/faces/source-detail-batches/active')).length>batchBefore,'active rematch status starts before later pages finish');
 releaseInbox();await restoring;inboxGate=null;ui.state.libraryView='unnamed';
 assert.equal(get('inbox-cards').children.length,1,'refresh does not replay prior pages');
 await ui.loadInbox(true);await ui.loadInbox(true);
 const oldOpen=get('inbox-cards').children[0];oldOpen.open=true;oldOpen.fire('toggle');await flush();
 failInboxSecond=true;await ui.loadInbox(false);
 assert.equal(get('inbox-cards').children.length,1,'first refreshed page survives later-page failure');
 failInboxSecond=false;await ui.loadInbox(false);
 assert.equal(get('inbox-cards').children.length,1,'refresh remains bounded');
 await ui.loadInbox(true);await ui.loadInbox(true);
 ui.state.selectedInboxFaces.clear();let releaseFirst,releaseStaleGroup;
 firstInboxGate=new Promise(resolve=>{releaseFirst=resolve;});groupGate=new Promise(resolve=>{releaseStaleGroup=resolve;});
 const refreshing=ui.loadInbox(false);await flush();
 const oldGroup=get('inbox-cards').children[0];const staleSelection=oldGroup.querySelector('.pa-inbox-group-select').fire('click');await flush();
 const staleSignal=calls.filter(c=>c.url.includes('/faces/inbox/groups/candidate%3A')).at(-1).options.signal;
 assert.equal(staleSignal.aborted,false,'old cards remain usable until first page replaces them');
 releaseFirst();firstInboxGate=null;await flush();await flush();
 assert.equal(staleSignal.aborted,true,'replacing old cards cancels their group request');
 releaseStaleGroup();groupGate=null;await staleSelection;await refreshing;
 assert.equal(ui.state.selectedInboxFaces.size,0,'old group selection cannot leak into the new list');
 const batchBeforeFailure=calls.filter(c=>c.url.includes('/faces/source-detail-batches/active')).length;
 ui.state.libraryView='faces';failInboxFirst=true;await ui.loadLibraryView();await flush();
 assert(calls.filter(c=>c.url.includes('/faces/source-detail-batches/active')).length>batchBeforeFailure,'list failure still loads running rematch status');
 failInboxFirst=false;ui.state.libraryView='unnamed';await ui.loadInbox(false);await ui.loadInbox(true);await ui.loadInbox(true);
 for(const g of get('inbox-cards').children.slice(1)){g.open=true;g.fire('toggle');await flush();await g.querySelector('.pa-inbox-group-more').fire('click');}
 const group22=get('inbox-cards').children[1];let group33=get('inbox-cards').children[2];
 assert.equal(group22.querySelector('.pa-inbox-group-faces').children.length,4);assert.equal(group33.querySelector('.pa-inbox-group-faces').children.length,4);
 // Refresh reconciles cards by person id and keeps the loaded image object.
 const originalCard=get('cards').children[0],originalImage=originalCard.avatarImage;
 people=[people[1],{...people[0],name:'最新人物名',revision:9,asset_count:42,collections:[{collection_id:4,name:'旅行'}]},...people.slice(2)];
 await ui.loadPeople(false);assert.deepEqual(ids(),[2,1,3]);
 const refreshed=get('cards').children[1];assert.equal(refreshed,originalCard);assert.equal(refreshed.avatarImage,originalImage);
 assert.equal(refreshed.personName.textContent,'最新人物名');assert.equal(refreshed.personCount.textContent,'42 张照片');
 assert.equal(refreshed.collectionLabels.children[0].textContent,'旅行');
 refreshed.fire('click');await flush();assert.equal(ui.state.person.revision,9,'click reads the refreshed person object');
 const browseBeforeReturn=calls.filter(c=>c.url.includes('/persons/browse?')).length;
 ui.backToLibrary();await flush();ui.backToLibrary();await flush();
 assert.equal(calls.filter(c=>c.url.includes('/persons/browse?')).length,browseBeforeReturn,'two fresh returns do not refetch people');
 const imageBeforeRevalidate=refreshed.avatarImage;await ui.loadPeople(false);
 assert.equal(get('cards').children[1].avatarImage,imageBeforeRevalidate,'explicit refresh revalidates without replacing the img element');
 const browseBeforeExpiry=calls.filter(c=>c.url.includes('/persons/browse?')).length;
 ui.state.peopleLastLoadedAt-=61000;ui.refreshChangedPeople();await flush();await flush();await flush();
 assert(calls.filter(c=>c.url.includes('/persons/browse?')).length>browseBeforeExpiry,'stale list is checked on focus without a token change');
 photoFixture=true;ui.state.person={person_id:3,name:'照片分页人物'};ui.state.collection=null;get('album').hidden=false;
 assert(await ui.loadPhotos(false));assert.equal(get('photos').children.length,60);assert.equal(ui.state.photoHasMore,true);
 assert(await ui.state.photoPager.retry());assert.equal(get('photos').children.length,120,'ordinary photo grid loads the next server page through its pager');
 assert(await ui.state.photoPager.retry());assert.equal(get('photos').children.length,125);assert.equal(ui.state.photoHasMore,false);
 assert.equal(new Set(ui.state.photoIds).size,125,'repeated pages do not duplicate loaded assets');
 const beforeAvatarChange=get('cards').children[1].avatarImage,changedFace='f'.repeat(64);
 people=people.map(p=>p.person_id===1?{...p,avatar_face_id:changedFace,thumbnail_url:`/api/v1/faces/${changedFace}/thumbnail`}:p);
 await ui.loadPeople(false);assert.notEqual(get('cards').children[1].avatarImage,beforeAvatarChange,'a changed avatar identity replaces the image');
 const queryBeforeRepeat=get('query').value;ui.state.selectedPeople.add(1);const browseBeforeMode=calls.filter(c=>c.url.includes('/persons/browse?')).length;
 await ui.setView(true);assert.equal(get('query').value,queryBeforeRepeat);assert(ui.state.selectedPeople.has(1));
 assert.equal(calls.filter(c=>c.url.includes('/persons/browse?')).length,browseBeforeMode,'same mode click preserves state and does not reload');
 ui.state.selectedPeople.clear();people=[people[1],people[0],...people.slice(2)];await ui.loadPeople(false);
 ui.state.libraryNavigationReady=false;await ui.loadInbox(true);await ui.loadInbox(true);
 group33=get('inbox-cards').children[2];group33.open=true;group33.fire('toggle');await flush();
 context.window.scrollY=1900;const atConfirm=calls.length;
 ui.state.selectAnchors.set('faces:inbox:list',group33.querySelector('.pa-inbox-group-faces').children[0].faceId);
 await group33.querySelector('.pa-inbox-group-faces').children[0].confirmButton.fire('click');assert.equal(calls.length,atConfirm+1);
 groups=groups.filter(id=>id!==11);group33.open=false;group33.fire('toggle');
 assert.equal(ui.state.selectAnchors.has('faces:inbox:list'),false,'collapse clears a nested face anchor through native HTMLCollection children');
 await flush();await flush();await flush();
 assert.equal(keys().length,1,'collapse refresh loads one bounded window');
 assert.deepEqual(ids(),[1,2,3]);assert.equal(context.window.scrollY,1800,'surviving visible card stays at the same viewport offset');
 assert.equal(ui.state.listCursor,revision+':3');
 await ui.loadPeople(true);assert.deepEqual(ids(),[1,2,3,4],'load more continues with refreshed cursors');
 // Naming from a later unnamed card refreshes its loaded extent and preserves album return scroll.
 context.window.scrollY=1850;get('cards').children[2].fire('click');await flush();
 assert.equal(ui.state.libraryPosition.y,1850);assert.equal(get('library').hidden,true);
 people=people.filter(p=>p.person_id!==3);revision++;
 await ui.refreshAfterWrite({changed:true,operation_id:'rename',operation_revision:1},'已命名');await flush();await flush();
 assert.deepEqual(ids(),[1,2,4]);assert.equal(get('library').hidden,true);
 context.window.scrollY=0;ui.backToLibrary();await flush();await flush();await flush();
 assert.equal(get('library').hidden,false);assert.equal(context.window.scrollY,1850);
 assert.equal(get('people').focusOptions.preventScroll,true);assert.deepEqual(ids(),[1,2,4]);
  people.push({person_id:3,name:null,revision:3,asset_count:5,thumbnail_url:null});revision++;
  const beforeBoundedRefresh=calls.filter(c=>c.url.includes('/persons/browse?')).length;
  await ui.refreshPeopleViews();assert.equal(ids().length,3,'deep refresh restores only the bounded three-page window');
  assert.equal(calls.filter(c=>c.url.includes('/persons/browse?')).length-beforeBoundedRefresh,3,'deep refresh never replays an unbounded page history');
 // Search/quality/kind changes intentionally start a new first page.
 get('query').value='new';const queryStart=calls.length;await ui.loadPeople(false);
 assert.equal(ui.state.peoplePages,1);assert.equal(ids().length,1);
 assert(!calls.slice(queryStart).some(c=>c.url.includes('cursor=')));
 get('query').value='';await ui.loadPeople(false);await ui.loadPeople(true);
 ui.state.qualityView='all';await ui.loadPeople(false);assert.equal(ui.state.peoplePages,1);
 get('inbox-kind').value='quality';await ui.loadInbox(false);await ui.loadInbox(true);
 assert.equal(ui.state.inboxPages,2);revision++;await ui.loadInbox(false);
 assert.equal(get('inbox-cards').children.length,2,'flat refresh requests one bounded page');
 get('inbox-kind').value='all';await ui.loadInbox(false);assert.equal(ui.state.inboxPages,1);
 let releaseGroup;groupGate=new Promise(resolve=>{releaseGroup=resolve;});
 const pendingGroup=get('inbox-cards').children[0];pendingGroup.open=true;pendingGroup.fire('toggle');await flush();
 const groupSignal=calls.filter(c=>c.url.includes('/faces/inbox/groups/candidate%3A')).at(-1).options.signal;
 await ui.loadInbox(true);assert.equal(groupSignal.aborted,false,'outer pagination leaves the group read active');
 releaseGroup();groupGate=null;await flush();await flush();
 assert(pendingGroup.querySelector('.pa-inbox-group-faces').children.length>0,'group renders after outer pagination');
 // A failed later page must leave the complete previously rendered list intact.
  await ui.loadPeople(false);await ui.loadPeople(true);const oldCards=get('cards').children.slice();failSecond=true;revision++;
 await ui.loadPeople(false);assert.equal(get('cards').children.length,2);assert.equal(get('cards').children[0],oldCards[0]);
 failSecond=false;await ui.loadPeople(false);assert.equal(get('cards').children.length,2);
 // An old request cannot overwrite a newer query or its scroll position.
 let resolve;delayed=new Promise(r=>{resolve=r;});get('query').value='slow';const pending=ui.loadPeople(false);
 get('query').value='fast';await ui.loadPeople(false);context.window.scrollY=321;
 resolve(ok({persons:[{person_id:999,name:'stale',asset_count:1}],has_more:false}));await pending;
 assert(!ids().includes(999));assert.equal(context.window.scrollY,321);
 // Collection directory paging stays lazy, deduplicates stable IDs, and does not replace the selected collection.
 await ui.loadCollections(false);get('collection-choice').value='7';await ui.loadCollections(true);
 assert.equal(get('collections').children.length,45);assert.equal(get('collection-choice').children.length,46);
 assert.equal(get('collection-choice').value,'7');assert.equal(new Set(get('collections').children.map(c=>c.dataset.collectionId)).size,45);
 // Member paging is independent; new members are not selected, and Shift only spans loaded person IDs.
 ui.state.collection={collection_id:7,instance_token:'a'.repeat(32),revision:1,name:'合集7',photo_count:2};
 ui.state.collectionMode='people';ui.state.collectionPeopleCursor=null;ui.state.collectionPeopleHasMore=false;
 get('album').hidden=false;get('library').hidden=true;get('collection-people').hidden=false;
 memberInitialFail=true;await ui.loadCollectionPeople(false);assert.equal(get('collection-people').children.length,0);
 assert.equal(get('collection-people-retry').hidden,false,'initial member failure exposes a retry action');
 await get('collection-people-retry').fire('click');assert.equal(get('collection-people').children.length,40);
 assert.equal(get('collection-people-retry').hidden,true,'successful retry hides its action');
 get('collection-manage-toggle').fire('click');
 await ui.loadCollectionPeople(true);assert.equal(get('collection-people').children.length,80);
 assert.equal(get('collection-people').children[40].selectionBox.checked,false,'auto-loaded members start unselected');
 const members=get('collection-people').children,first=members[0],shiftTarget=members[40];
 first.selectionBox.checked=true;first.selectionBox.events.change();
 shiftTarget.selectionBox.checked=true;shiftTarget.selectionBox.events.click({stopPropagation(){},preventDefault(){},shiftKey:true});
 assert.equal(ui.state.collectionSelectedPeople.size,41,'Shift range is scoped to currently loaded members');
 assert(ui.state.collectionSelectedPeople.has(1000)&&ui.state.collectionSelectedPeople.has(1040));
 let releaseMembers;memberGate=new Promise(resolve=>{releaseMembers=resolve;});
 const concurrentBefore=calls.filter(c=>c.url.includes('/people?')).length,pendingMemberPage=ui.loadCollectionPeople(true);
 const duplicateMemberPage=ui.loadCollectionPeople(true);await duplicateMemberPage;
 assert.equal(maxMemberActive,1,'the member cursor has at most one request in flight');
 assert.equal(calls.filter(c=>c.url.includes('/people?')).length-concurrentBefore,1,'duplicate near-bottom calls do not duplicate a page request');
 releaseMembers(ok({collection:{collection_id:7,instance_token:'a'.repeat(32),revision:1},people:collectionMembers.slice(80),has_more:false,next_cursor:null}));
 await pendingMemberPage;memberGate=null;
 memberRevision=2;ui.state.collectionPeopleCursor='80';ui.state.collectionPeopleHasMore=true;ui.state.collectionSelectedPeople.add(1000);
 await ui.loadCollectionPeople(true);
 assert.equal(ui.state.collectionPeopleStale,true,'a changed collection revision blocks old member results');
 assert.equal(get('collection-people').children.length,0);assert.equal(ui.state.collectionSelectedPeople.size,0);
 // Collection person-member avatars retain the original batch-selection behavior.
 ui.state.collectionPeopleStale=false;ui.state.collectionPeopleManage=true;ui.state.collectionSelectedPeople=new Set([1000]);
 await ui.loadCollectionPeople(false);const member=get('collection-people').children[0],memberAvatar=member.avatarPicture;
 const selectedMember=ui.state.collectionSelectedPeople.has(1000),personBeforeAvatar=ui.state.person;
 member.fire('click',{target:memberAvatar.children[0],shiftKey:false});
 assert.notEqual(ui.state.collectionSelectedPeople.has(1000),selectedMember,'member avatar selects or deselects the person');
 assert.equal(ui.state.person,personBeforeAvatar,'member avatar does not navigate to the person album in management');
 // Ordinary person avatars also keep selecting their card in batch mode.
 ui.state.batchMode=true;ui.state.selectedPeople=new Set();
 const personCard=get('cards').children[0],personAvatar=personCard.avatarPicture;
 personCard.fire('click',{target:personAvatar.children[0],shiftKey:false});
 assert(ui.state.selectedPeople.has(personCard.personId),'person avatar click uses the existing card selection behavior');
 // A standalone collection-face avatar opens its source photo; its body toggles and Shift adds a loaded range.
 ui.state.collectionFacesManage=true;ui.state.collectionFacesStale=false;ui.state.collectionPeopleBusy=false;
 ui.state.collectionFaceLoadedIds=['face-a','face-b'];ui.state.collectionFaceAnchor=null;ui.state.selectedCollectionFaces.clear();
 const faceCardA=ui.collectionFaceCard({face_id:'face-a',asset_id:81,status:'CURRENT'});
 const faceCardB=ui.collectionFaceCard({face_id:'face-b',asset_id:82,status:'CURRENT'});
 assert.notEqual(faceCardA.selectionBox.parent,faceCardA.avatarPicture,'checkbox is outside the standalone-face avatar');
 faceCardA.fire('click',{target:faceCardA,shiftKey:false});assert(ui.state.selectedCollectionFaces.has('face-a'));
 faceCardA.fire('click',{target:faceCardA.avatarPicture.children[0],shiftKey:false,currentTarget:faceCardA});
 assert.equal(ui.state.previewAssetId,81,'standalone-face avatar opens its source photo');
 faceCardB.fire('click',{target:faceCardB,shiftKey:true});
 assert.deepEqual(Array.from(ui.state.selectedCollectionFaces),['face-a','face-b'],'Shift adds the loaded standalone-face range');
 // Returning from a collection restores its own directory card anchor, even if
 // the previous person directory had a different position or layout changed.
 ui.state.libraryNavigationReady=true;ui.state.libraryView='collections';ui.state.returnCollection=null;
 get('library').hidden=false;get('album').hidden=true;
 ui.state.libraryPosition={y:100,anchors:[{key:'person:1',top:0}]};
 context.window.scrollY=1850;
 ui.openCollection(collections[20]);await flush();
 const collectionPosition=ui.state.libraryPosition;
 assert.equal(collectionPosition.y,1850,'opening from the directory saves the collection scroll');
 assert.equal(collectionPosition.anchors[0].key,'collection:19','return position is anchored to a visible collection card');
 collectionOffset=200;context.window.scrollY=25;
 ui.openCollection(collections[21]);await flush();
 assert.equal(ui.state.libraryPosition,collectionPosition,'an album-side collection entry preserves the original directory anchor');
 ui.backToLibrary();await flush();await flush();
 assert.equal(context.window.scrollY,2050,'return keeps the same collection card at the same viewport offset after layout changes');
 // The number of automatic list reads is independent of the previously loaded depth.
 for(let id=100;id<114;id++) { groups.push(id);groupFaces.set(id,groupFaces.get(22).map(face=>({...face}))); }
 ui.state.libraryNavigationReady=false;ui.state.libraryView='faces';get('library').hidden=false;
 get('inbox-kind').value='all';await ui.loadInbox(false);
 const listCalls=()=>calls.filter(c=>c.url.includes('/faces/inbox/groups?')).length;
 let before=listCalls();await ui.loadInbox(false);assert.equal(listCalls()-before,1,'one-page refresh performs one list request');
 for(let i=0;i<9;i++)await ui.loadInbox(true);
 assert.equal(ui.state.inboxPages,10);
 const expanded=get('inbox-cards').children.slice(0,3);
 for(const item of expanded){item.open=true;item.fire('toggle');await flush();await item.querySelector('.pa-inbox-group-more').fire('click');}
 const groupCalls=()=>calls.filter(c=>c.url.includes('/faces/inbox/groups/candidate%3A')).length;
 before=listCalls();const beforeGroups=groupCalls();await ui.loadInbox(false);
 assert.equal(listCalls()-before,1,'ten-page refresh performs one list request');
 assert(groupCalls()-beforeGroups<=1,'other expanded groups are not replayed');
 // Resume in the middle and page backward without overwriting the forward cursor.
 for(let i=0;i<5;i++)await ui.loadInbox(true);
 context.window.scrollY=2100;await ui.loadInbox(false);
 assert(ui.state.inboxPreviousCursor,'deep window exposes a previous cursor');
 const tail=ui.state.inboxCursor;const existing=keys()[0];await ui.loadInbox('before');
 assert.equal(keys().length,2);assert.equal(keys()[1],existing);assert.equal(ui.state.inboxCursor,tail);
 // A visible open group restores one member window around its visible face.
 context.window.innerHeight=600;context.window.scrollY=0;
 const active=get('inbox-cards').children[1];
 get('inbox-cards').children[0].getBoundingClientRect=()=>({top:1000,bottom:1100});
 active.getBoundingClientRect=()=>({top:0,bottom:600});active.open=true;await active.openGroup();
 const activeFaces=active.querySelector('.pa-inbox-group-faces').children;
 activeFaces.forEach((face,index)=>{face.getBoundingClientRect=()=>({top:index*100,bottom:index*100+100});});
 const oldGroupRequests=groupCalls();await ui.loadInbox(false);
 const requests=calls.filter(c=>c.url.includes('/faces/inbox/groups/candidate%3A')).slice(oldGroupRequests);
 assert.equal(requests.length,1,'only the visible open group is restored');
 assert(new URL(requests[0].url,'http://local').searchParams.has('anchor'),'group read uses a visible face anchor');
 const targetGroup=get('inbox-cards').children[0];targetGroup.open=true;
 const savedFace=targetGroup.querySelector('.pa-inbox-group-faces').children[0].faceId;
 ui.state.inboxReplay={binding:ui.state.inboxBinding,target:1,oldGroups:new Map(),position:{y:0,anchors:[{key:targetGroup.groupKey,top:0}],group:{key:targetGroup.groupKey,anchors:[{key:'face:'+savedFace,top:0}]}},expanded:[targetGroup.groupKey]};
 failGroup=true;await ui.loadInbox(false);let retryGroup=get('inbox-cards').children[0];
 assert.equal(retryGroup.restoreAnchors[0],savedFace,'failed initial recovery keeps deep face anchor');
 failGroup=false;await retryGroup.querySelector('.pa-inbox-group-more').fire('click');
 assert(new URL(calls.at(-1).url,'http://local').searchParams.get('anchor').includes(savedFace),'retry requests the original anchor');
 const restoredGroup=retryGroup,groupMore=restoredGroup.querySelector('.pa-inbox-group-more');
 failGroup=true;await groupMore.fire('click');assert.equal(groupMore.hidden,false);assert.equal(groupMore.textContent,'重试加载');
 failGroup=false;await groupMore.fire('click');assert.notEqual(groupMore.textContent,'重试加载');
 assert(restoredGroup.querySelector('.pa-inbox-group-faces').children.length>0,'group retry restores a bounded window');
 // Browser scroll clamping is not user input; actual wheel input cancels restoration.
 context.window.innerHeight=600;context.window.scrollY=1800;
 let releaseClamp;firstInboxGate=new Promise(resolve=>{releaseClamp=resolve;});
 let pendingClamp=ui.loadInbox(false);await flush();context.window.scrollY=0;releaseClamp();await pendingClamp;firstInboxGate=null;
 assert(context.window.scrollY>0,'DOM scroll clamp still restores the anchor');
 let releaseWheel;firstInboxGate=new Promise(resolve=>{releaseWheel=resolve;});
 pendingClamp=ui.loadInbox(false);await flush();context.window.listeners.wheel.forEach(fn=>fn());context.window.scrollY=321;releaseWheel();await pendingClamp;firstInboxGate=null;
 assert.equal(context.window.scrollY,321,'user scrolling cancels pending restoration');

})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    script_path = tmp_path / "person-loaded-pages.js"
    script_path.write_text(script, encoding="utf-8")
    result = subprocess.run(
        [node, str(script_path)], cwd=Path(__file__).resolve().parents[2],
        capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
