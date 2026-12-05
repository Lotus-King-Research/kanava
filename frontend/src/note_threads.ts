import {api,button,dialog,el,emptyState,input,operation,report,select} from './client';
import {motion} from './motion';
import {timestamp} from './dates';
import {iconButton} from './navigation_icons';
import {PairDisclosure} from './surface_motion';
import {ThreadComposer,flushThreadInput,type ComposeHost} from './thread_composer';
import {noteTypes, type Note, type NoteTools} from './editorial';
import {renderNoteBody} from './note_body';
import {ExternalReviewPane} from './external_reviews';

interface Task {id:string;state:string;error:{code:string;message:string}|null;updated_at:string}
export interface ThreadNote extends Note {reply_count:number;task:Task|null;activity?:string;created_at?:string;edition_name?:string;depth?:number;cursor?:number;
  translator_result?:{applied:boolean;stale:boolean;before:string;after:string;captured_before?:string;proposed_after?:string;draft_sequence:number|null;outcome:string}}
interface Page {entries:ThreadNote[];total:number;next_before:number|null}
export interface ThreadHost extends Omit<ComposeHost,'posted'> {allNotes:()=>Promise<void>;navigate:(note:Note)=>Promise<void>;references:()=>Promise<void>;notes:NoteTools;currentPassage?:()=>void|Promise<void>}
const author=(note:Note)=>note.actor==='completed-package-import'?`Imported evidence · ${note.imported_note_id ?? ''}`:note.actor==='translator-ai'?'Translator · AI':note.actor==='agent'?'Agent':'Reviewer';
const stateOf=(note:Note)=>note.state==='resolved'?'completed':note.state;
/** A note's state as every surface names it: Open, Resolved or Closed. */
const stateNames:Record<string,string>={open:'Open',completed:'Resolved',closed:'Closed'};
const assignment=(note:Note)=>note.assigned_to==='unassigned'?'Unassigned':note.assigned_to==='translator'?'Translator · AI':'Reviewer';
/** A post's saved revisions, newest first, in a dialog. */
export async function postHistory(projectId:string,note:Note){
  const modal=dialog('Note history'),list=el('div');modal.append(list);
  const load=async(before=0)=>{const page=await api<{entries:{entity_version:number;created_at:string;value:Note}[];next_before:number|null}>(`/projects/${projectId}/editorial/${note.annotation_id}/history?before=${before}`);if(!modal.isConnected)return;
    for(const item of page.entries){const row=el('section','thread-card');row.append(el('small','muted',`Revision ${item.entity_version} · ${stateNames[stateOf(item.value)]??stateOf(item.value)} · ${assignment(item.value)}`),el('p','thread-prose',item.value.body));if(item.value.closure_reason)row.append(el('p','muted',item.value.closure_reason));list.append(row);}
    if(page.next_before!==null){const more=button('Earlier revisions',async()=>{await load(page.next_before!);more.remove();},'quiet');list.append(more);}};await load();
}
/** Closing without resolving asks why; the dialog stays until the close is saved. */
export function closeReasonDialog(close:(reason:string)=>Promise<boolean>){
  const modal=dialog('Close without resolving'),reason=el('textarea','thread-input');reason.rows=3;reason.setAttribute('aria-label','Reason for closing');
  modal.append(reason,button('Close note',async()=>{if(!reason.value.trim()){reason.focus();return;}if(await close(reason.value))modal.close();},'primary'));reason.focus();
}

/** Marks the characters [start, end) of a node's text, across the spans its formatting splits it into. */
function markRange(node:HTMLElement,start:number,end:number){
  const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT),parts:[Text,number,number][]=[];let offset=0;
  for(let text=walker.nextNode() as Text|null;text;text=walker.nextNode() as Text|null){const length=Array.from(text.data).length,from=Math.max(start-offset,0),to=Math.min(end-offset,length);if(from<to)parts.push([text,from,to]);offset+=length;}
  for(const [text,from,to] of parts){const chars=Array.from(text.data);text.data=chars.slice(0,from).join('');text.after(el('mark','',chars.slice(from,to).join('')),document.createTextNode(chars.slice(to).join('')));}
}
export interface FoundText {annotation_id:string;field:string;start:number;end:number;text_sha256:string}

class ThreadCard {
  readonly root=el('article','thread-card');private header=el('div','thread-post-header');private body=el('div','thread-post-body');
  private meta=el('div','thread-meta');private actions=el('div','thread-actions');private job=el('div','thread-job');private jobMotion=new PairDisclosure('thread-job-'+operation());
  private comments=new PairDisclosure('comments-'+operation());private messages=el('div','thread-messages');private compose=el('div');
  private commentsButton=iconButton('notes','Replies',()=>this.toggleComments());private messageRows=new Map<string,HTMLElement>();
  private loading=0;private commentIntent=0;private lastReplies=-1;private lastActivity='';private commentCursor=0;private hasMore=false;private draft?:ThreadComposer;private editing?:ThreadComposer;private busy=false;
  note:ThreadNote;
  constructor(note:ThreadNote,private host:ThreadHost,private changed:()=>Promise<void>){
    this.note=note;this.root.dataset.note=note.annotation_id;this.commentsButton.setAttribute('aria-controls',this.comments.node.id);
    this.commentsButton.setAttribute('aria-expanded','false');this.comments.content.append(this.messages,this.compose);
    this.jobMotion.content.append(this.job);this.root.append(this.header,this.body,this.meta,this.jobMotion.node,this.actions,this.comments.node);this.update(note,true);
  }
  update(note:ThreadNote,force=false){
    if(!force&&JSON.stringify(this.note)===JSON.stringify(note))return;const previous=this.note;this.note=note;
    const bodyKey=(value:ThreadNote)=>JSON.stringify([value.body,value.body_marks,value.assets,value.anchor_text,value.anchor_side,value.raw_apparatus,value.reference,value.variants]);
    this.root.dataset.state=stateOf(note);this.root.dataset.assigned=note.assigned_to??'reviewer';
    const time=timestamp(note.created_at??note.updated_at,'muted');
    this.header.replaceChildren(el('span','thread-author',author(note)),time);
    // A note's kind shows when it is not the conversation's own: research references and Pedurma apparatus.
    if(note.type!=='editorial')this.header.append(el('span','thread-type',noteTypes[note.type]));
    if(!this.host.sourceAnchor){
      if(note.segment_id){const jump=button(`Passage ${String(note.segment_id).padStart(2,'0')}`,()=>this.host.navigate(note),'quiet thread-scope');jump.title=note.edition_name??'Open the attached pair';this.header.append(jump);}
      else this.header.append(el('span','thread-scope muted','Project'));
    }
    for(const sid of note.additional_segments??[]){this.header.append(button(`Passage ${String(sid).padStart(2,'0')}`,()=>this.host.navigate({...note,segment_id:sid}),'quiet thread-scope'));}
    if(!this.editing&&(force||bodyKey(previous)!==bodyKey(note))){this.body.replaceChildren();if(note.anchor_text){const anchor=el('blockquote',note.anchor_side==='source'?'tibetan':'',note.anchor_text);anchor.dataset.noteField='anchor_text';this.body.append(anchor);}this.body.append(renderNoteBody(note));
      if(note.raw_apparatus){const raw=el('p','thread-prose tibetan',note.raw_apparatus);raw.dataset.noteField='raw_apparatus';this.body.append(raw);}
      if(note.reference){const reference=el('details','thread-result');reference.append(el('summary','','Reference · '+(note.reference.title||'Earlier text')),el('p','muted',[note.reference.author,note.reference.locator].filter(Boolean).join(' · ')),el('blockquote','thread-prose',note.reference.passage));this.body.append(reference);}
      if(note.variants.length){const variants=el('details','thread-result');variants.append(el('summary','','Variant readings'));for(const v of note.variants)variants.append(el('small','muted',v.witness+' · '+v.locator),el('p','thread-prose tibetan',v.reading));this.body.append(variants);}
    }
    const status=stateOf(note);this.meta.replaceChildren(el('span','thread-state',stateNames[status]??status),el('span','muted thread-assignment',assignment(note)));
    if(status==='closed'&&note.closure_reason)this.meta.append(el('p','thread-closure',note.closure_reason));
    if(this.host.segmentId===null&&note.edition_name)this.meta.append(el('span','muted',note.edition_name));
    if(note.anchor_status==='unresolved')this.meta.append(el('small','muted','Attached to an earlier text selection'));
    this.commands();this.task();
    this.commentsButton.dataset.tooltip=`${note.reply_count} ${note.reply_count===1?'reply':'replies'} · add a reply`;
    const count=el('span','thread-comment-count',String(note.reply_count));count.setAttribute('aria-hidden','true');this.commentsButton.querySelector('.thread-comment-count')?.remove();this.commentsButton.append(count);
    if(this.comments.open&&(note.reply_count!==this.lastReplies||(note.activity??'')!==this.lastActivity))void this.loadComments().catch(report);
  }
  private commands(){
    const focused=this.actions.contains(document.activeElement)?document.activeElement?.getAttribute('aria-label'):null;
    this.commentsButton.disabled=this.busy;
    const roles=el('div','thread-action-group');roles.role='group';roles.setAttribute('aria-label','Thread assignment');
    for(const [role,label] of [['reviewer','Reviewer'],['translator','Translator · AI']] as const){if(role==='translator'&&this.note.tags?.includes('golden-edition'))continue;const control=iconButton(role,'Assign to '+label,()=>this.change({assigned_to:(this.note.assigned_to??'reviewer')===role?'unassigned':role}));const active=(this.note.assigned_to??'reviewer')===role;control.setAttribute('aria-pressed',String(active));control.removeAttribute('title');control.dataset.tooltip=active?'Unassign '+label:'Assign to '+label;roles.append(control);}
    const states=el('div','thread-action-group');states.role='group';states.setAttribute('aria-label','Thread status');
    for(const [value,icon,label] of [['open','open','Reopen note'],['completed','check','Resolve note'],['closed','close','Close without resolving']] as const){const control=iconButton(icon,label,()=>value==='closed'?this.closeReason():this.change({state:value}));control.setAttribute('aria-pressed',String(stateOf(this.note)===value));control.disabled=stateOf(this.note)===value;states.append(control);}
    const more=el('div','thread-action-group');more.role='group';more.setAttribute('aria-label','Note tools');
    more.append(iconButton('editor','Edit note',()=>this.editPost()),iconButton('style','Edit note details',()=>this.host.notes.edit(this.note)),iconButton('history','Note history',()=>this.history()));
    if(this.note.segment_id)more.append(iconButton('navigate','Reattach to the selected text',()=>this.host.notes.reattach(this.note)));
    this.note.variants.forEach((variant,index)=>more.append(button(`Apply ${variant.witness||'variant'} reading`,()=>this.host.notes.variant(this.note,index),'quiet thread-variant')));
    this.actions.replaceChildren(roles,states,el('span','spacer'),more,this.commentsButton);
    this.actions.querySelectorAll<HTMLButtonElement>('button').forEach(b=>{if(this.busy)b.disabled=true;});
    if(focused&&!this.busy){const match=[...this.actions.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')].find(b=>b.getAttribute('aria-label')===focused);(match??this.actions.querySelector<HTMLButtonElement>('button:not(:disabled)'))?.focus({preventScroll:true});}
  }
  private async change(patch:Record<string,unknown>,expectedRevision=this.note.entity_version){
    if(this.busy)return;this.busy=true;const focused=this.actions.contains(document.activeElement)?document.activeElement?.getAttribute('aria-label'):null;this.commands();
    try{await this.host.prepare?.();await api(`/projects/${this.host.projectId}/threads/${this.note.annotation_id}`,'PATCH',{
      operation_id:operation(),edition_id:this.note.translation_edition_id??this.host.editionId,expected_revision:expectedRevision,...patch});
      document.dispatchEvent(new Event('kanava:notes-changed'));await this.changed();
    }catch(error){report(error);await this.changed();}finally{this.busy=false;this.commands();if(focused)this.actions.querySelector<HTMLElement>(`[aria-label="${focused}"]`)?.focus({preventScroll:true});}
  }
  private async history(){await postHistory(this.host.projectId,this.note);}
  private async closeReason(){const expectedRevision=this.note.entity_version;closeReasonDialog(async reason=>{await this.change({state:'closed',reason},expectedRevision);return stateOf(this.note)==='closed';});}
  private async editPost(){
    await flushThreadInput();if(!this.root.isConnected)return;
    if(this.editing){this.editing=undefined;this.update(this.note,true);return;}
    this.editing=new ThreadComposer({...this.host,editionId:this.note.translation_edition_id??this.host.editionId,posted:this.changed},undefined,this.note);
    this.editing.root.addEventListener('thread:edited',event=>{this.editing=undefined;this.update({...this.note,...(event as CustomEvent<Note>).detail},true);});this.body.replaceChildren(this.editing.root);this.editing.focus();
  }
  private task(){
    const task=this.note.task;if(!task||this.note.assigned_to!=='translator'||stateOf(this.note)!=='open'){void this.jobMotion.set(false).then(()=>{if(!this.jobMotion.open)this.job.replaceChildren();});return;}this.job.replaceChildren();void this.jobMotion.set(true);
    const label=task.state==='completed'?'Translator replied · review pending':`Translator · ${task.state}`;
    this.job.append(el('span','thread-job-status',label));this.job.setAttribute('role','status');
    if(task.error)this.job.append(el('p','thread-job-error',task.error.message));
    if(['queued','running'].includes(task.state))this.job.append(iconButton('pause','Pause translator',async()=>{await api(`/jobs/${task.id}/control`,'POST',{action:'pause'});await this.changed();}));
    else this.job.append(iconButton('refresh','Retry translator on current text',async()=>{await api(`/projects/${this.host.projectId}/threads/${this.note.annotation_id}/retry`,'POST',{
      operation_id:operation(),edition_id:this.note.translation_edition_id??this.host.editionId,expected_revision:this.note.entity_version});await this.changed();}));
  }
  /** One of this note's fields, or a reply's, for search to mark; a reply's opens the replies. */
  async field(id:string,name:string){
    if(id===this.note.annotation_id)return this.body.querySelector<HTMLElement>(`[data-note-field="${name}"]`);
    if(!this.comments.open)await this.toggleComments();
    return this.messageRows.get(id)?.querySelector<HTMLElement>(`[data-note-field="${name}"]`)??null;
  }
  private async toggleComments(){
    await flushThreadInput();if(!this.root.isConnected)return;
    const open=!this.comments.open;if(!open&&this.comments.node.contains(document.activeElement))this.commentsButton.focus({preventScroll:true});this.commentsButton.setAttribute('aria-expanded',String(open));
    if(open&&!this.draft)await this.reply(this.note,false);
    const intent=++this.commentIntent;if(open){this.compose.inert=true;this.draft?.setAvailable(false);}
    const moving=this.comments.set(open);
    try {if(open)await this.loadComments();}
    finally {
      await moving;await this.comments.settled();
      if(intent===this.commentIntent&&this.root.isConnected&&open&&this.comments.open){
        this.compose.inert=false;this.draft?.setAvailable(true);
        if(!this.note.reply_count&&document.activeElement===this.commentsButton)this.draft?.focus();
      }
    }
  }
  private async reply(parent:Note,focus=true){
    await flushThreadInput();if(!this.root.isConnected)return;
    this.draft=new ThreadComposer({...this.host,editionId:this.note.translation_edition_id??this.host.editionId,segmentId:this.note.segment_id,posted:async()=>{await this.changed();await this.loadComments();}},parent);
    this.compose.replaceChildren();if(parent.annotation_id!==this.note.annotation_id)this.compose.append(el('small','muted','Replying to '+author(parent)),el('blockquote','thread-reply-context',parent.body));
    this.compose.append(this.draft.root);if(focus)this.draft.focus();
  }
  private async loadComments(after=0){
    const ticket=++this.loading,entries:ThreadNote[]=[];let cursor=after,next:number|null=null,thread:ThreadNote=this.note;
    const wanted=after||this.lastReplies<0?30:Math.max(30,this.messageRows.size+(this.hasMore?0:Math.max(0,this.note.reply_count-this.lastReplies)));
    do {
      const page=await api<{thread:ThreadNote;entries:ThreadNote[];next_after:number|null}>(`/projects/${this.host.projectId}/threads/${this.note.annotation_id}/comments?after=${cursor}`);
      if(ticket!==this.loading||!this.root.isConnected)return;
      entries.push(...page.entries);thread=page.thread;next=page.next_after;cursor=next??0;
    }while(cursor&&entries.length<wanted);
    this.lastReplies=thread.reply_count;this.lastActivity=thread.activity??'';this.update(thread);
    if(!after){const ids=new Set(entries.map(n=>n.annotation_id));for(const [id,node]of this.messageRows)if(!ids.has(id)){node.remove();this.messageRows.delete(id);}}
    for(const note of entries){
      let row=this.messageRows.get(note.annotation_id);if(row?.dataset.version===String(note.entity_version))continue;
      if(!row){row=el('article','thread-comment');row.dataset.comment=note.annotation_id;this.messageRows.set(note.annotation_id,row);this.messages.append(row);}
      row.dataset.version=String(note.entity_version);row.style.setProperty('--thread-depth',String(Math.min(2,(note.depth??1)-1)));
      const heading=el('div','thread-comment-header');heading.append(el('span','thread-author',author(note)),timestamp(note.created_at??note.updated_at,'muted'),iconButton('reply','Reply',()=>this.reply(note)));
      const prose=el('p','thread-prose',note.body);prose.dataset.noteField='body';row.replaceChildren(heading,prose);
      if(note.parent_annotation_id&&note.parent_annotation_id!==this.note.annotation_id){const parent=this.messageRows.get(note.parent_annotation_id);if(parent){const excerpt=parent.querySelector('.thread-prose')?.textContent??'';const context=button('↳ '+excerpt.slice(0,90)+(excerpt.length>90?'…':''),()=>{parent.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});},'quiet thread-parent-context');context.setAttribute('aria-label','Show the reply it answers');row.insertBefore(context,row.lastChild);}}
      if(note.translator_result){const r=note.translator_result,result=el('details','thread-result');result.append(el('summary','',r.applied?'AI draft change · inspect':r.stale?'Not applied · inspect response':'Translator response'));
        if(r.applied||r.proposed_after!==undefined&&r.proposed_after!==r.captured_before){result.append(el('small','muted','Before · captured text'),el('div','thread-prose',r.captured_before??r.before),el('small','muted',r.applied?'After · working draft':'Proposed · not applied'),el('div','thread-prose',r.proposed_after??r.after));}row.append(result);
      }
    }
    this.hasMore=next!==null;this.commentCursor=entries.at(-1)?.cursor??this.commentCursor;
    this.comments.content.querySelector('.thread-more-comments')?.remove();if(next!==null)this.messages.after(button('More replies',()=>this.loadComments(next!),'quiet thread-more-comments'));
  }
  dispose(){this.loading++;this.comments.dispose();this.jobMotion.dispose();this.root.remove();}
}

export class ThreadPane {
  private list=el('div','thread-list');private summary=el('span','thread-summary muted');private paging=el('div','thread-paging');
  private search=input('','Search posts and comments…');private status=select(['all','open','completed','closed'].map(value=>({value,label:value==='all'?'All states':stateNames[value]})),'all');
  private scope=select([{value:'all',label:'All project notes'},{value:'project',label:'Project-wide only'}],'all');
  private kind=select([{value:'all',label:'Every kind'},...(['editorial','research','pedurma'] as const).map(value=>({value,label:noteTypes[value]}))],'all');
  private cards=new Map<string,ThreadCard>();private ticket=0;private timer=0;private debounce=0;private alive=true;
  private filters=new PairDisclosure('note-filters-'+operation());private help=new PairDisclosure('note-help-'+operation());
  private loading=false;private next:number|null=null;private pressed=()=>{};
  private composer:ThreadComposer;
  private externalReviews:ExternalReviewPane|null=null;
  constructor(readonly root:HTMLElement,private host:ThreadHost){this.composer=new ThreadComposer({...host,posted:()=>this.refresh(),details:(type,body)=>host.notes.edit(undefined,undefined,{type,body})});}
  async mount(){
    this.root.classList.add('thread-pane');this.root.dataset.segment=String(this.host.segmentId??'project');
    const top=el('div','thread-pane-rail'),context=el('span','thread-context',this.host.sourceAnchor?'Source notes':this.host.segmentId===null?'Project notes':`Passage ${String(this.host.segmentId).padStart(2,'0')}`),actions=el('div','thread-pane-actions');
    actions.role='group';actions.setAttribute('aria-label','Notes navigation');
    if(this.host.segmentId!==null&&!this.host.sourceAnchor)actions.append(iconButton('navigate','All project notes',this.host.allNotes));
    const filter=iconButton('filter','Filter notes',async()=>{if(this.filters.open&&this.filters.node.contains(document.activeElement))filter.focus({preventScroll:true});filter.setAttribute('aria-expanded',String(!this.filters.open));await this.filters.set(!this.filters.open);if(this.filters.open)this.search.focus({preventScroll:true});});filter.setAttribute('aria-controls',this.filters.node.id);filter.setAttribute('aria-expanded','false');
    const info=iconButton('info','About notes',()=>{info.setAttribute('aria-expanded',String(!this.help.open));return this.help.set(!this.help.open);});info.setAttribute('aria-controls',this.help.node.id);info.setAttribute('aria-expanded','false');
    actions.append(filter,info);top.append(context,actions);
    this.search.type='search';this.search.setAttribute('aria-label','Search notes');this.status.setAttribute('aria-label','Note status filter');this.scope.setAttribute('aria-label','Show notes for');this.kind.setAttribute('aria-label','Note kind filter');
    this.filters.content.append(this.search,this.status,this.kind);if(this.host.segmentId===null)this.filters.content.append(this.scope);
    if(this.host.sourceAnchor) this.help.content.append(el('p','','These Notes stay with the source reading in its original edition.'));
    else this.help.content.append(el('p','','Notes lists the project\'s notes on every passage and on the whole project: editorial comments, research references and Pedurma apparatus.'),
      el('p','','Translator queues AI work. Reviewer assigns human review. Select the active assignment again to unassign.'),
      el('p','','Complete addressed requests. Close with a reason if incomplete. Reopen to request more translator work.'));
    this.summary.role='status';this.root.replaceChildren(top,this.help.node,this.filters.node,this.composer.root,this.summary,this.list,this.paging);
    if(this.host.segmentId!==null&&!this.host.sourceAnchor){this.externalReviews=new ExternalReviewPane(this.host.editionId,this.host.segmentId,this.host.currentPassage);this.root.append(this.externalReviews.root);}
    // The sources notes cite, the project's bibliography and witnesses, are in References.
    if(!this.host.sourceAnchor&&this.host.segmentId===null){const references=button('References',()=>this.host.references(),'quiet thread-references');this.root.append(references);}
    this.pressed=()=>filter.setAttribute('aria-pressed',String(this.filtered()));
    const changed=()=>{this.pressed();this.ticket++;clearTimeout(this.debounce);this.list.inert=true;this.debounce=window.setTimeout(()=>void this.refresh().catch(report),180);};
    this.search.oninput=event=>{if(!(event as InputEvent).isComposing)changed();};this.search.addEventListener('compositionend',changed);this.status.onchange=this.scope.onchange=this.kind.onchange=changed;
    await this.refresh();this.poll();
  }
  private poll(){clearTimeout(this.timer);this.timer=window.setTimeout(async()=>{if(!this.alive||!this.root.isConnected||this.root.closest('[hidden]'))return;try{if(!this.loading)await this.load(0,false);}catch{/* Keep current threads and drafts during a transient failure. */}this.poll();},1800);}
  async refresh(){await this.load(0,true);}
  private async load(before=0,reset=false){
    const ticket=++this.ticket;this.loading=true;
    const params=new URLSearchParams({edition_id:this.host.editionId,scope:this.host.segmentId===null?this.scope.value:'pair',state:this.status.value,query:this.search.value});
    if(this.kind.value!=='all')params.set('type',this.kind.value);
    if(this.host.segmentId!==null)params.set('segment_id',String(this.host.segmentId));
    if(this.host.sourceAnchor){params.set('source_start',String(this.host.sourceAnchor.start));params.set('source_end',String(this.host.sourceAnchor.end));}
    const wanted=before||reset?20:Math.max(20,this.cards.size);
    try{
      let cursor=before,page:Page;const entries:ThreadNote[]=[];
      do {
        params.set('before',String(cursor));page=await api<Page>(`/projects/${this.host.projectId}/threads?${params}`);
        if(ticket!==this.ticket||!this.alive||!this.root.isConnected)return;
        entries.push(...page.entries);cursor=page.next_before??0;
      }while(cursor&&entries.length<wanted);
      if(!before){
        const keep=new Set(entries.map(n=>n.annotation_id));
        for(const [id,card] of this.cards)if(!keep.has(id)&&!( !reset&&card.root.contains(document.activeElement))){card.dispose();this.cards.delete(id);}
      }
      for(const note of entries){let card=this.cards.get(note.annotation_id);
        if(!card){card=new ThreadCard(note,this.host,()=>this.load(0,false));this.cards.set(note.annotation_id,card);this.list.append(card.root);card.root.animate({opacity:[0,1],transform:['translateY(3px)','translateY(0)']},motion('fast'));}else card.update(note);
      }
      // Reorder only when necessary: untouched reply composers keep native focus.
      if(!before){let previous:HTMLElement|null=null;for(const note of entries){const node=this.cards.get(note.annotation_id)!.root;
        if(previous?previous.nextElementSibling!==node:this.list.firstElementChild!==node){if(previous)previous.after(node);else this.list.prepend(node);}previous=node;
      }}
      this.list.querySelector('.thread-empty')?.remove();if(!page.total&&!this.cards.size){const empty=emptyState(this.host.segmentId===null?'No notes match this view.':'No notes on this passage yet.',button('Write a note',()=>this.composer.focus()));empty.classList.add('thread-empty');this.list.append(empty);}
      this.summary.textContent=`${page.total} ${page.total===1?'note':'notes'}`;
      this.paging.replaceChildren();this.next=page.next_before;if(page.next_before!==null)this.paging.append(button('More notes',()=>this.load(page.next_before!,false),'quiet'));
      document.dispatchEvent(new Event('kanava:note-counts-refresh'));
    }finally{if(ticket===this.ticket){this.loading=false;this.list.inert=false;}}
  }
  private filtered(){return !!this.search.value||this.status.value!=='all'||this.scope.value!=='all'||this.kind.value!=='all';}
  /** Brings a note into view, as when search found it, and marks the words search matched: filters clear and pages load until it is there. */
  async reveal(id:string,found?:FoundText){
    let card=this.cards.get(id);
    if(!card&&this.filtered()){this.search.value='';this.status.value=this.scope.value=this.kind.value='all';this.pressed();await this.refresh();card=this.cards.get(id);}
    for(let pages=0;!card&&this.next!==null&&pages<50;pages++){await this.load(this.next,false);card=this.cards.get(id);}
    if(!card)throw new Error('This note is no longer in Notes. Search again.');
    card.root.scrollIntoView({block:'center'});card.root.dataset.found='true';
    if(!found)return;
    const node=await card.field(found.annotation_id,found.field);
    if(!node)throw new Error('The matched note text is no longer shown. Search again.');
    const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(node.textContent??''));
    if([...new Uint8Array(bytes)].map(value=>value.toString(16).padStart(2,'0')).join('')!==found.text_sha256)throw new Error('The note changed after search. Search again.');
    markRange(node,found.start,found.end);node.querySelector('mark')?.scrollIntoView({block:'center'});
  }
  dispose(){this.alive=false;this.ticket++;clearTimeout(this.timer);clearTimeout(this.debounce);this.filters.dispose();this.help.dispose();this.externalReviews?.dispose();for(const card of this.cards.values())card.dispose();}
}
