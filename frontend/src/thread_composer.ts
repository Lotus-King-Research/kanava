import {recoveryStorage} from './account';
import {api,ApiError,button,clientId,dialog,el,operation,select} from './client';
import {iconButton} from './navigation_icons';
import {bindFormRecovery,settleFormRecovery} from './form_recovery';
import {noteTypes,type Note,type NoteInput} from './editorial';

export interface SourceNoteAnchor {start:number;end:number;text:string}
export interface ComposeHost {sourceAnchor?:SourceNoteAnchor;projectId:string;editionId:string;libraryId:string;segmentId:number|null;prepare?:()=>Promise<void>;posted:()=>Promise<void>;
  /** A research reference or Pedurma apparatus continues in the note's details, which hold its citation or readings. */
  details?:(type:NoteInput['type'],body:string)=>Promise<void>}
const composingInputs=new Set<HTMLElement>();
export function threadComposing(){return composingInputs.size>0;}
export async function flushThreadInput(){while(composingInputs.size)await new Promise<void>(resolve=>{const node=composingInputs.keys().next().value!;node.addEventListener('compositionend',()=>resolve(),{once:true});});}
type Role='reviewer'|'translator'|'unassigned';
/** classic: the project notes' composer. conversation: the passage conversation's one quiet line, which opens as you write. */
export type ComposerVariant='classic'|'conversation';
interface Attempt {op:string;id:string;body:string;assigned:Role;revision:number}
interface Journal {body:string;assigned:Role;attempt?:Attempt;baseRevision?:number;baseBody?:string}
/** Submitted messages and newer typing never share a mutable request object. */
export class ThreadComposer {
  readonly root=el('section','thread-composer');readonly text=el('textarea','thread-input');
  private status=el('span','thread-compose-status');private hint=el('p','thread-assignment-hint');
  private assigned:Role='translator';private initial:Role='translator';private attempt?:Attempt;private busy=false;private composing=false;private available=true;
  private ask=button('Ask the translator',()=>this.assign('translator'),'conversation-ask');private keys=el('kbd','conversation-keys','⌘↵');
  private reviewer=iconButton('reviewer','Assign to Reviewer',()=>this.assign('reviewer'));
  private translator=iconButton('translator','Assign to Translator · AI',()=>this.assign('translator'));
  private send:HTMLButtonElement;private editBase=0;private editOriginal='';
  private conflict=iconButton('history','Compare changed note',()=>this.compare());
  private kind=select((['editorial','research','pedurma'] as const).map(value=>({value,label:noteTypes[value]})),'editorial');
  readonly key:string;
  constructor(private host:ComposeHost,private parent?:Note,private edit?:Note,private variant:ComposerVariant='classic'){
    const conversation=variant==='conversation'&&!edit;
    this.send=conversation?button(parent?'Reply':'Add note',()=>this.submit(),'conversation-send'):iconButton('send',edit?'Update note':parent?'Post reply':'Post note',()=>this.submit());
    this.key=`kanava-thread:${host.libraryId}:${clientId}:${host.projectId}:${host.editionId}:${host.segmentId??'project'}:${edit?.annotation_id??('new:'+ (parent?.annotation_id??'root'))}`;
    if(host.sourceAnchor)this.key+=':'+host.sourceAnchor.start+':'+host.sourceAnchor.end;
    this.text.rows=3;this.text.setAttribute('aria-label',edit?'Edit note':parent?'Write a reply':'Write a note');
    this.text.placeholder=parent?'Add to the conversation…':'What needs attention in this passage?';
    if(host.segmentId===null&&!parent)this.text.placeholder='Add a project-wide note…';
    if(conversation){this.root.dataset.variant='conversation';this.text.rows=1;this.text.placeholder=parent?'Reply…':'New note…';this.text.setAttribute('aria-label',parent?'Reply to this note':'New note');}
    // A new note in the conversation asks no one until you ask the translator; the project notes keep asking it by default.
    this.initial=edit?(edit.assigned_to??'reviewer'):parent||conversation||host.sourceAnchor?'reviewer':'translator';
    this.text.value=edit?.body??'';this.assigned=this.initial;this.editBase=edit?.entity_version??0;this.editOriginal=edit?.body??'';
    try{const saved=JSON.parse(recoveryStorage.getItem(this.key)??'null') as Journal|null;if(saved){this.text.value=saved.body;this.assigned=saved.assigned;this.attempt=saved.attempt;this.editBase=saved.baseRevision??this.editBase;this.editOriginal=saved.baseBody??this.editOriginal;}}catch{this.status.textContent='The local recovery copy could not be read.';}
    const rail=el('div','thread-compose-rail'),roles=el('div','thread-role-group');roles.role='group';roles.setAttribute('aria-label','Who the note goes to');
    if(conversation){if(!parent&&!host.sourceAnchor)roles.append(this.ask);roles.setAttribute('aria-label','Who the thread goes to');}else if(!parent&&!edit&&!host.sourceAnchor)roles.append(this.reviewer,this.translator);
    this.conflict.hidden=true;
    // A new note says what kind it is; research references and Pedurma apparatus go on to their details.
    const typed=!parent&&!edit&&!host.sourceAnchor&&!!host.details;this.kind.setAttribute('aria-label','Kind of note');this.kind.classList.add('thread-kind');this.kind.hidden=!typed;this.kind.onchange=()=>{roles.hidden=this.kind.value!=='editorial';this.sync();};
    rail.append(roles,...(typed?[this.kind]:[]),this.status,this.conflict);if(conversation)rail.append(this.keys);rail.append(this.send);this.root.append(this.text,rail,this.hint);
    if(conversation){this.root.addEventListener('focusin',()=>this.sync());this.root.addEventListener('focusout',()=>requestAnimationFrame(()=>this.sync()));}
    this.text.addEventListener('compositionstart',()=>{this.composing=true;composingInputs.add(this.text);this.sync();});
    this.text.addEventListener('compositionend',()=>{this.composing=false;composingInputs.delete(this.text);this.retain();this.sync();});
    this.text.addEventListener('input',event=>{if(!(event as InputEvent).isComposing&&!this.composing){if(this.status.textContent!=='Draft kept on this device')this.status.textContent='Draft kept on this device';this.retain();}this.sync();});
    this.root.addEventListener('keydown',event=>{if(event.key==='Enter'&&(event.ctrlKey||event.metaKey)&&!event.altKey&&!event.repeat&&!event.isComposing&&!this.composing){event.preventDefault();event.stopPropagation();void this.submit();}});
    bindFormRecovery<Journal>(this.root,this.key,({value,message,saved})=>{
      if(!this.composing&&this.text.value!==value.body)this.text.value=value.body;
      this.assigned=value.assigned;this.attempt=value.attempt;this.editBase=value.baseRevision??this.editBase;this.editOriginal=value.baseBody??this.editOriginal;
      const post=saved as Note|undefined;if(this.edit&&post)this.edit=post;
      this.status.textContent=post&&this.text.value&&(this.edit?this.text.value!==post.body:true)?'Posted · newer typing kept':message;
      this.conflict.hidden=!(this.edit&&!post&&message.startsWith('This post changed elsewhere'));this.sync();
      if(this.edit&&post&&!this.composing&&this.text.value===post.body){recoveryStorage.removeItem(this.key);this.root.dispatchEvent(new CustomEvent('thread:edited',{detail:post}));}
    });
    this.status.role='status';this.sync();
    if(this.attempt)this.status.textContent='Note unconfirmed · send again to reconcile';
    else if(this.text.value&&!edit)this.status.textContent='Recovered unsent draft';
  }
  private assign(role:Role){this.assigned=this.assigned===role?(this.variant==='conversation'?'reviewer':'unassigned'):role;this.retain();this.sync();}
  private retain(){
    try{if(this.text.value||this.attempt||!this.parent&&!this.edit&&this.assigned!==this.initial)recoveryStorage.setItem(this.key,JSON.stringify({body:this.text.value,assigned:this.assigned,attempt:this.attempt,baseRevision:this.editBase,baseBody:this.editOriginal}));else recoveryStorage.removeItem(this.key);}
    catch{this.status.textContent='Local recovery unavailable · keep this pane open';}
  }
  private sync(){
    // A research reference or Pedurma apparatus may start empty: its details hold the rest.
    this.send.disabled=!this.available||this.busy||this.composing||(!this.text.value.trim()&&!this.attempt&&this.kind.value==='editorial');
    this.send.setAttribute('aria-busy',String(this.busy));
    this.reviewer.setAttribute('aria-pressed',String(this.assigned==='reviewer'));this.translator.setAttribute('aria-pressed',String(this.assigned==='translator'));
    this.reviewer.removeAttribute('title');this.translator.removeAttribute('title');
    this.reviewer.dataset.tooltip=this.assigned==='reviewer'?'Unassign Reviewer':'Assign to Reviewer';
    this.translator.dataset.tooltip=this.assigned==='translator'?'Unassign Translator · AI':'Assign to Translator · AI';
    this.hint.hidden=!!this.parent||!!this.edit||this.assigned==='reviewer'||(this.assigned==='translator'&&this.host.segmentId===null);
    this.hint.textContent=this.assigned==='unassigned'?'Unassigned':'Translation changes are saved as drafts.';
    if(this.variant==='conversation'&&!this.edit){
      this.ask.setAttribute('aria-pressed',String(this.assigned==='translator'));
      if(!this.parent)this.send.textContent=this.host.sourceAnchor?'Post note':this.kind.value!=='editorial'?'Add details…':this.assigned==='translator'?'Send':'Add note';
      this.hint.textContent='The translator replies here, and any change it makes is saved as a draft.';
      // The field opens while you write in it, and stays open while it holds words or an unconfirmed post.
      this.root.toggleAttribute('data-open',this.root.contains(document.activeElement)||!!this.text.value||!!this.attempt||this.assigned!==this.initial||!!this.status.textContent&&this.status.textContent!=='Posted');
    }
  }
  setAvailable(value:boolean){this.available=value;this.text.disabled=!value;this.sync();}
  focus(){this.text.focus({preventScroll:true});}
  async submit(){
    if(!this.available||this.busy||this.composing)return;
    if(this.kind.value!=='editorial'&&this.host.details&&!this.attempt){
      // The note continues in its details dialog, which saves it with its citation or readings.
      const body=this.text.value;this.text.value='';recoveryStorage.removeItem(this.key);const type=this.kind.value as NoteInput['type'];this.kind.value='editorial';this.sync();
      await this.host.details(type,body);return;
    }
    if(!this.text.value.trim()&&!this.attempt)return;
    this.attempt??={op:operation(),id:this.edit?.annotation_id??operation(),body:this.text.value,assigned:this.assigned,revision:this.editBase};
    const sent=this.attempt;this.busy=true;this.retain();this.status.textContent='Posting…';this.sync();
    try{
      await this.host.prepare?.();
      let saved:Note;
      const path=`/projects/${this.host.projectId}/threads`;
      if(this.edit)saved=await api<Note>(path+'/'+sent.id,'PATCH',{operation_id:sent.op,edition_id:this.host.editionId,expected_revision:sent.revision,body:sent.body});
      else saved=await api<Note>(path,'POST',{operation_id:sent.op,note_id:sent.id,edition_id:this.host.editionId,
        segment_id:this.host.segmentId,parent_id:this.parent?.annotation_id??null,body:sent.body,assigned_to:sent.assigned,
        ...(!this.parent&&this.host.sourceAnchor?{source_anchor:this.host.sourceAnchor}:{})});
      settleFormRecovery<Journal>(this.key,j=>j.attempt?.op===sent.op,j=>{
        const next=structuredClone(j);delete next.attempt;
        if(this.edit){next.baseRevision=saved.entity_version;next.baseBody=saved.body;}
        else if(next.body===sent.body&&next.assigned===sent.assigned)next.body='';
        return next;
      },'Posted',saved);
      document.dispatchEvent(new Event('kanava:notes-changed'));
      await this.host.posted();
      if(!this.text.value&&!this.edit&&this.root.isConnected)this.focus();
    }catch(error){
      this.conflict.hidden=!(this.edit&&error instanceof ApiError&&error.status===409);
      const message=error instanceof ApiError&&error.status===409?'Note changed elsewhere. Reopen to compare with the local draft.':error instanceof ApiError?error.message:'Note unconfirmed · local draft retained. Send again to retry.';
      if(error instanceof ApiError&&error.status>=400&&error.status<500&&![408,429].includes(error.status))settleFormRecovery<Journal>(this.key,j=>j.attempt?.op===sent.op,j=>{const next=structuredClone(j);delete next.attempt;return next;},message);
      this.status.textContent=message;
    }finally{this.busy=false;this.sync();}
  }
  private async compare(){
    if(!this.edit||this.busy)return;
    const current=await api<Note>(`/projects/${this.host.projectId}/editorial/notes/${this.edit.annotation_id}`);
    if(!this.root.isConnected)return;
    const modal=dialog('Compare note changes',true);
    modal.append(el('h3','','Saved note'),el('p','thread-prose',current.body),el('h3','','Recovered draft'),el('p','thread-prose',this.text.value),
      button('Use saved note',()=>{this.edit=current;this.editBase=current.entity_version;this.editOriginal=current.body;this.text.value=current.body;this.attempt=undefined;recoveryStorage.removeItem(this.key);this.conflict.hidden=true;modal.close();this.root.dispatchEvent(new CustomEvent('thread:edited',{detail:current}));},'quiet'),
      button('Keep recovered draft',async()=>{this.edit=current;this.editBase=current.entity_version;this.editOriginal=current.body;this.attempt=undefined;this.retain();modal.close();await this.submit();},'primary'));
  }

}
