import {api, el, button, report} from './client';
import {iconButton} from './navigation_icons';
import {PairDisclosure} from './surface_motion';
import {renderText} from './text';
import type {Mark} from './types';
import './translation-versions.css';

interface Version {record_id:string;cursor:number;version:number;kind:'draft'|'accepted';text:string;text_sha256:string;
  timestamp:string;author:string;saved_by:string;activity:string;text_changed:boolean;current:boolean;marks:Mark[]}
interface Page {items:Version[];total:number;current_id:string|null;edition_name:string;next_before:number|null}
const role=(value:string)=>value==='translator'?'Translator · AI':value==='reviewer'?'Reviewer · human':'Authorship not recorded';

/** Read-only history; viewing and copying never touch translation or Ready state. */
export class TranslationVersionsPane {
  readonly root=el('aside','version-inspector');
  private scroll=el('div','version-scroll');private list=el('div','version-list');
  private status=el('p','version-status');private context=el('p','version-context');
  private more=button('Older versions',()=>this.loadOlder(),'quiet version-more');
  private fresh=button('New versions · show latest',()=>this.refresh(),'quiet version-fresh');
  private items=new Map<string,{value:Version;node:HTMLElement;comparison:PairDisclosure}>();
  private help=new PairDisclosure('version-help');private alive=true;private ticket=0;private loading=false;
  private timer=0;private before:number|null=null;private total=0;private latest=0;
  private endpoint:string;
  constructor(readonly editionId:string,readonly segmentId:number,closed:()=>Promise<void>){
    this.endpoint=`/editions/${editionId}/segments/${segmentId}/versions`;
    this.root.id='translation-versions';this.root.setAttribute('aria-label','Translation versions');
    const heading=el('header','version-pane-header'),title=el('h2','','Versions'),tools=el('div','version-pane-tools');
    tools.role='group';tools.setAttribute('aria-label','Version history actions');
    const info=iconButton('info','About versions',async()=>{const open=!this.help.open;info.setAttribute('aria-expanded',String(open));await this.help.set(open);});
    info.setAttribute('aria-controls',this.help.node.id);info.setAttribute('aria-expanded','false');
    tools.append(info,iconButton('refresh','Refresh versions',()=>this.refresh()),iconButton('close','Close versions',closed));heading.append(title,tools);
    this.help.content.append(el('p','','Every successful translation save is retained, including autosaves, undo, AI edits and accepted revisions. Nothing here changes your working text.'),
      el('p','','Translator always means AI; Reviewer always means human. Text authorship is kept separate from the person who accepted or saved a checkpoint.'),
      el('p','','SHA-256 identifies the exact translated string encoded as UTF-8. Spaces, line breaks and punctuation count. Identical hashes mean identical text, even when formatting, alignment or acceptance changed. Times use your local time zone; hovering reveals the original timestamp.'));
    this.status.role='status';this.status.textContent='Loading saved versions…';this.fresh.hidden=true;this.more.hidden=true;
    this.scroll.append(this.context,this.help.node,this.status,this.fresh,this.list,this.more);this.root.append(heading,this.scroll);
  }
  async mount(){try{await this.refresh();}finally{this.poll();}}
  private clear(){for(const item of this.items.values())item.comparison.dispose();this.items.clear();this.list.replaceChildren();}
  private async copy(text:string,label:string){await navigator.clipboard.writeText(text);this.status.textContent=label+' copied';}
  private card(value:Version){
    const node=el('article','version-entry');node.dataset.version=value.record_id;node.dataset.ordinal=String(value.version);
    const heading=el('div','version-entry-heading'),name=el('h3','',`Version ${value.version}`),badge=el('span','version-current','Current');
    badge.hidden=!value.current;heading.append(name,badge);
    const time=el('time','version-time',new Date(value.timestamp).toLocaleString(undefined,{year:'numeric',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'}));
    time.dateTime=value.timestamp;time.title=value.timestamp;
    const attribution=el('p','version-author',role(value.author));attribution.dataset.role=value.author;
    const activity=el('p','version-activity',value.activity+(value.text_changed?'':' · text unchanged'));
    if(value.saved_by!==value.author)activity.append(document.createTextNode(` · saved by ${role(value.saved_by)}`));
    const text=el('div','version-text');renderText(text,value.text,value.marks);if(!value.text)text.append(el('span','version-empty','Empty translation'));
    const hash=el('div','version-hash'),code=el('code','',value.text_sha256);code.setAttribute('aria-label',`SHA-256 of version ${value.version}`);
    const hashText=el('div','version-hash-text');hashText.append(el('span','version-hash-label','SHA-256'),code);hash.append(hashText,iconButton('copy','Copy version hash',()=>this.copy(value.text_sha256,'Hash')));
    const actions=el('div','version-entry-actions');actions.role='group';actions.setAttribute('aria-label',`Version ${value.version} actions`);
    const comparison=new PairDisclosure('version-compare-'+value.record_id);let fetched=false;
    const compare=iconButton('history','Compare with previous version',async()=>{
      const open=!comparison.open;compare.setAttribute('aria-expanded',String(open));const moving=comparison.set(open);
      if(open&&!fetched){comparison.content.replaceChildren(el('p','muted','Loading previous version…'));
        try{const result=await api<{previous:Version|null}>(this.endpoint+'/'+value.record_id+'/comparison');if(!this.alive||!node.isConnected)return;
          const old=result.previous;comparison.content.replaceChildren();
          if(old){comparison.content.append(el('p','version-compare-label',`Previous · version ${old.version}`),el('div','version-text',old.text||'Empty translation'));
            comparison.content.append(el('p','version-compare-label',old.text===value.text?'Translated string unchanged':'This version'),el('div','version-text',value.text||'Empty translation'));}
          fetched=true;
        }catch(error){comparison.content.replaceChildren(el('p','muted','Could not load the comparison. Close and reopen to retry.'));report(error);}
      }await moving;
    });compare.disabled=value.version===1;compare.setAttribute('aria-expanded','false');compare.setAttribute('aria-controls',comparison.node.id);
    actions.append(compare,iconButton('copy','Copy version text',()=>this.copy(value.text,'Translation')));
    node.append(heading,time,attribution,activity,text,hash,actions,comparison.node);
    return {value,node,comparison};
  }
  private insert(page:Page){
    for(const value of page.items)if(!this.items.has(value.record_id)){const item=this.card(value);this.items.set(value.record_id,item);}
    const ordered=[...this.items.values()].sort((a,b)=>b.value.cursor-a.value.cursor);
    for(const [position,item] of ordered.entries()){item.node.querySelector<HTMLElement>('.version-current')!.hidden=item.value.record_id!==page.current_id;if(this.list.children[position]!==item.node)this.list.insertBefore(item.node,this.list.children[position]??null);}
    this.total=page.total;this.latest=ordered[0]?.value.cursor??0;this.context.textContent=`Passage ${String(this.segmentId).padStart(2,'0')} · ${page.edition_name}`;
    this.status.textContent=`${page.total} saved ${page.total===1?'version':'versions'} · autosaves included`;
  }
  async refresh(){
    const ticket=++this.ticket;this.loading=true;this.more.disabled=true;this.root.setAttribute('aria-busy','true');
    try{const page=await api<Page>(this.endpoint);if(!this.alive||ticket!==this.ticket)return;
      this.clear();this.insert(page);this.before=page.next_before;this.more.hidden=this.before===null;this.fresh.hidden=true;this.scroll.scrollTop=0;
      if(!page.total)this.list.append(el('p','version-empty','No translation has been saved for this pair yet. Its first saved translation will appear here.'));
    }catch(error){if(this.alive&&ticket===this.ticket)this.status.textContent='Could not load versions. Use Refresh to retry.';throw error;}
    finally{if(ticket===this.ticket){this.loading=false;this.more.disabled=false;this.root.removeAttribute('aria-busy');}}
  }
  private async loadOlder(){
    if(this.loading||this.before===null)return;const ticket=++this.ticket;this.loading=true;this.more.disabled=true;
    try{const page=await api<Page>(this.endpoint+'?before='+this.before);if(!this.alive||ticket!==this.ticket)return;
      this.insert(page);this.before=page.next_before;this.more.hidden=this.before===null;
    }finally{if(ticket===this.ticket){this.loading=false;this.more.disabled=false;}}
  }
  private poll(){clearTimeout(this.timer);this.timer=window.setTimeout(async()=>{
    if(!this.alive||!this.root.isConnected||this.root.closest('[hidden]'))return;
    try{if(!this.loading){const ticket=this.ticket;const page=await api<Page>(this.endpoint+'?limit=1');if(!this.alive)return;
      if(ticket===this.ticket&&!this.loading&&page.items[0]?.cursor!==this.latest&&page.total!==this.total){
        const selection=getSelection();const selecting=!!selection&&!selection.isCollapsed&&!!selection.anchorNode&&this.root.contains(selection.anchorNode);
        if(this.scroll.scrollTop<4&&!this.list.contains(document.activeElement)&&!selecting&&!this.help.open&&![...this.items.values()].some(item=>item.comparison.open))await this.refresh();
        else{this.fresh.textContent=`${Math.max(1,page.total-this.total)} newer ${page.total-this.total===1?'version':'versions'} · show latest`;this.fresh.hidden=false;}
      }
    }}catch{/* A transient polling failure does not replace the visible history. */}this.poll();
  },1800);}
  dispose(){this.alive=false;this.ticket++;clearTimeout(this.timer);this.help.dispose();this.clear();this.root.remove();}
}
