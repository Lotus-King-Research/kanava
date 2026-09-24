import {button, el, input} from './client';
import {capture, readText, restoreSelection} from './text';
import type {SegmentState} from './types';

// Corrections describe offsets in the retained source, never a replacement text string.
// The Tibetan line itself is the editing surface: Space splits the word at the caret,
// Backspace or Delete joins across a boundary or a selection, and ⌘Z undoes. Any input
// that would change the source text is refused, so only boundaries can change.
export function wordBoundaries(source:HTMLElement,state:SegmentState,key:string,save:(boundaries:number[],reason:string)=>Promise<void>,closed:()=>void){
  const text=state.segment.source_text,chars=Array.from(text);const initial=(state.source_tokens?.tokens??[]).slice(0,-1).map(t=>t.end);
  let cuts=[...initial];const undo:number[][]=[],redo:number[][]=[];let conflict=false;let recovered:{cuts:number[];reason:string}|null=null;
  const same=(a:number[],b:number[])=>a.length===b.length&&a.every((n,i)=>n===b[i]);
  const panel=el('section','word-boundary-editor');panel.setAttribute('aria-label','Source word boundaries');
  const status=el('p','muted boundary-status');status.setAttribute('role','status');
  const reason=input('','Reason (optional)');reason.className='boundary-reason';reason.setAttribute('aria-label','Word grouping reason');
  const help=el('p','muted boundary-help','Place the caret in the Tibetan and press Space to split a word there. Press Backspace or Delete at a boundary, or select across words, to join them; ⌘Z undoes. Saving keeps a new word snapshot, and the translation mapping then needs review. Esc closes and keeps your changes in local recovery.');help.id=`boundary-help-${crypto.randomUUID()}`;help.hidden=true;
  const about=button('?',()=>{help.hidden=!help.hidden;about.setAttribute('aria-expanded',String(!help.hidden));},'quiet boundary-about');about.setAttribute('aria-label','About word boundaries');about.setAttribute('aria-expanded','false');about.setAttribute('aria-controls',help.id);
  const store=()=>{if(conflict)return;try{if(!reason.value&&same(cuts,initial)){localStorage.removeItem(key);return;}localStorage.setItem(key,JSON.stringify({source:text,snapshot:state.source_tokens?.token_snapshot_id??null,preference:state.source_token_preference_version,cuts,reason:reason.value}));}catch{status.textContent='These word boundaries could not be saved to local recovery.';}};
  try{const pending=JSON.parse(localStorage.getItem(key)??'null');if(pending){const valid=pending.source===text&&Array.isArray(pending.cuts)&&pending.cuts.every((n:unknown)=>typeof n==='number'&&Number.isInteger(n)&&n>0&&n<chars.length)&&typeof pending.reason==='string';if(valid){recovered={cuts:[...new Set<number>(pending.cuts)].sort((a,b)=>a-b),reason:pending.reason};if(pending.snapshot===(state.source_tokens?.token_snapshot_id??null)&&pending.preference===state.source_token_preference_version){cuts=recovered.cuts;reason.value=recovered.reason;status.textContent='Recovered unsaved word boundaries.';}else{conflict=true;status.textContent='The saved grouping has changed. Review your recovered boundaries against the current source before saving them as a new correction.';}}else{conflict=true;status.textContent='The local word-boundary recovery copy does not match this source.';}}}catch{conflict=true;status.textContent='The local word-boundary recovery copy could not be read.';}
  const submit=button('Save',async()=>{
    if(conflict)throw new Error('Review the recovered boundaries or discard them first.');if(same(cuts,initial))throw new Error('Split or join a word before saving.');
    const splits=cuts.filter(n=>!initial.includes(n)).length,joins=initial.filter(n=>!cuts.includes(n)).length;
    const why=reason.value.trim()||`Corrected Tibetan word boundaries of passage ${state.segment.segment_id} in the editor: ${splits} ${splits===1?'split':'splits'}, ${joins} ${joins===1?'join':'joins'}.`;
    submit.disabled=true;store();const sent=localStorage.getItem(key);try{await save([...cuts],why);if(localStorage.getItem(key)===sent)localStorage.removeItem(key);closed();}finally{submit.disabled=false;sync();}
  },'primary');submit.setAttribute('aria-label','Save word boundaries');
  const discard=button('Discard',()=>{localStorage.removeItem(key);closed();},'quiet');discard.setAttribute('aria-label','Discard boundary edits');
  const sync=()=>{submit.disabled=conflict||same(cuts,initial);};
  // The words are spans of the unchanged source; readText() and scalar offsets are unaffected.
  const render=()=>{const selected=document.activeElement===source?capture(source):null,offsets=[0,...cuts,chars.length];source.replaceChildren(...offsets.slice(1).map((end,i)=>el('span','source-word',chars.slice(offsets[i],end).join(''))));if(selected)restoreSelection(source,selected);sync();};
  const change=(next:number[])=>{if(conflict){status.textContent='Review the recovered boundaries or discard them before changing more.';return;}const sorted=[...new Set(next)].sort((a,b)=>a-b);if(same(sorted,cuts))return;undo.push(cuts);redo.length=0;cuts=sorted;render();store();};
  const step=(from:number[][],to:number[][])=>{const previous=from.pop();if(!previous)return;to.push(cuts);cuts=previous;render();store();};
  const join=(backward:boolean)=>{
    const selected=capture(source);if(!selected)return;const offsets=[0,...cuts,chars.length];
    if(selected.start!==selected.end){const start=[...offsets].reverse().find(n=>n<=selected.start)??0,end=offsets.find(n=>n>=selected.end)??chars.length;change(cuts.filter(n=>n<=start||n>=end));return;}
    const at=selected.start,edge=cuts.includes(at)?at:backward?[...cuts].reverse().find(n=>n<at):cuts.find(n=>n>at);
    if(edge!==undefined)change(cuts.filter(n=>n!==edge));
  };
  const controller=new AbortController(),on={signal:controller.signal};
  source.addEventListener('beforeinput',event=>{
    if(event.inputType==='insertCompositionText')return;event.preventDefault();
    const selected=capture(source);
    if(event.inputType==='insertText'&&/^\s+$/.test(event.data??'')){if(selected&&selected.start===selected.end&&selected.start>0&&selected.start<chars.length)change([...cuts,selected.start]);}
    else if(event.inputType.startsWith('delete'))join(event.inputType.includes('Backward'));
    else if(event.inputType==='historyUndo')step(undo,redo);
    else if(event.inputType==='historyRedo')step(redo,undo);
  },on);
  // Composition cannot be cancelled; restore the unchanged source once it ends.
  source.addEventListener('input',()=>{if(readText(source)!==text)render();},on);
  source.addEventListener('compositionend',()=>render(),on);
  for(const type of ['paste','drop','cut'])source.addEventListener(type,event=>event.preventDefault(),on);
  source.addEventListener('keydown',event=>{
    if(event.isComposing)return;
    const key=event.key.toLowerCase(),command=(event.metaKey||event.ctrlKey)&&!event.altKey;
    if(event.key==='Escape'){event.preventDefault();event.stopPropagation();store();closed();}
    else if(event.key==='Enter'){event.preventDefault();if(command&&!submit.disabled)submit.click();}
    // The browser keeps no undo history for refused input, so ⌘Z is handled here.
    else if(command&&key==='z'||event.ctrlKey&&!event.altKey&&key==='y'){event.preventDefault();if(event.shiftKey||key==='y')step(redo,undo);else step(undo,redo);}
  },on);
  if(conflict&&recovered)panel.prepend(button('Review recovered boundaries',()=>{if(!recovered)return;cuts=[...recovered.cuts];reason.value=recovered.reason;conflict=false;status.textContent='Recovered boundaries shown. Saving creates a new correction from the current snapshot.';render();store();},'primary'));
  reason.oninput=store;
  const hint=el('span','muted boundary-hint','Space splits · Backspace joins');hint.setAttribute('aria-hidden','true');
  panel.append(hint,about,reason,el('span','spacer'),discard,submit,help,status);
  source.contentEditable='true';source.spellcheck=false;source.dataset.boundaries='editing';source.setAttribute('aria-describedby',help.id);source.setAttribute('aria-label','Tibetan word boundaries · Space splits a word, Backspace joins');render();
  return {node:panel,persist:store,
    focus:()=>{source.focus({preventScroll:true});},
    // Return the line to plain, read-only source text.
    restore:()=>{controller.abort();source.removeAttribute('contenteditable');source.removeAttribute('aria-describedby');source.removeAttribute('aria-label');delete source.dataset.boundaries;source.textContent=text;}};
}
