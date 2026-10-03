import {recoveryStorage} from './account';
import {api, ApiError, button, clientId, dialog, el, field, input, operation, report, select} from './client';
import {motion} from './motion';
import {iconButton} from './navigation_icons';
import {PairDisclosure} from './surface_motion';
import {bindFormRecovery,settleFormRecovery} from './form_recovery';
import {dictionaryEntry} from './dictionaries';
import {glossaryColumns, csvText} from './glossary_data';
import {policyJournals, flushPolicies, beginPolicyComposition, endPolicyComposition} from './policy_drafts';
import {PolicyPane} from './policies';
import type {DictionaryEntry, Edition} from './types';

type Collection = {id:string; name:string; kind:'glossary'|'padma'; editable:boolean; active:boolean; count:number|null; incomplete?:number; scope?:string; in_use?:boolean; installed?:boolean; catalog_id?:string};
type Overview = {collections:Collection[]; selected_id:string|null; selection_version:number; legacy_selection:boolean};
type Match = {kind:'glossary'|'padma'; collection_id:string; collection_name:string; entry_id:string; row?:number; cells?:string[]; editable:boolean} & Partial<DictionaryEntry>;
type Results = {entries:Match[]; total:number; next_offset:number|null; unavailable:{id:string; name:string; state:string}[]};
type Quick = {cells:string[]; attempt?:{operation_id:string; client_id:string; language:string; patches:{entry_id:string; before:null; after:string[]; after_id:null}[]}};
interface Actions {table:(id:string,entry?:string)=>Promise<void>; legacy:(root:HTMLElement)=>Promise<PolicyPane>; dictionaries:()=>Promise<void>}

export class GlossaryPane {
  private data!:Overview;
  private collection=''; private query=''; private across=false; private ticket=0; private timer=0;
  private content=el('div','glossary-content'); private help=el('section','glossary-help');
  private results=el('div','glossary-results'); private resultStatus=el('p','muted glossary-search-status');
  private legacyRoot=el('div','glossary-legacy'); private legacyPane:PolicyPane|null=null; private legacyFlight:Promise<PolicyPane>|null=null;
  private advanced!:PairDisclosure; private quickBusy=false; private changingCollection=false; private quickState:(()=>void)|null=null; private helpSequence=0; private helpScroll=0; private helpOpen=false;
  constructor(private root:HTMLElement,private projectId:string,private edition:Edition,private library:string,private actions:Actions) {}
  private get endpoint(){return `/projects/${this.projectId}/glossary`;}
  private get current(){return this.data.collections.find(c=>c.id===this.collection);}
  private get quickKey(){return `kanava-glossary-quick:${this.library}:${clientId}:${this.collection}`;}
  async mount() {
    this.root.classList.add('glossary-pane');
    this.root.addEventListener('glossary:help',()=>void this.toggleHelp());
    // The collections stay current on their own (C5): coming back to this window after it was hidden reads them
    // again, unless you are working in the pane: a quick entry under way, or the entry editor, which keeps its own draft.
    const returned=()=>{if(!this.root.isConnected){document.removeEventListener('visibilitychange',returned);return;}
      if(document.visibilityState!=='visible'||this.legacyPane||this.legacyFlight||this.root.closest('[hidden]')||this.root.contains(document.activeElement)||this.quickBusy||recoveryStorage.getItem(this.quickKey))return;
      void this.refresh().catch(()=>{});};
    document.addEventListener('visibilitychange',returned);
    this.data=await api<Overview>(`${this.endpoint}?edition_id=${this.edition.translation_edition_id}`);
    if(!this.root.isConnected)return;
    this.collection=this.data.selected_id??this.data.collections.find(c=>c.editable&&c.active)?.id??'';
    this.root.replaceChildren(this.content,this.help);this.help.hidden=true;this.helpText();this.render();
    const [drafts,locals]=await Promise.all([
      api<{items:{id:string;name:string;policy_id:string}[];next_before:number|null}>(`/editions/${this.edition.translation_edition_id}/policy-drafts`),policyJournals(this.library)]);
    if(!this.root.isConnected)return;
    const ids=new Set(drafts.items.map(d=>d.id));
    for(const local of locals)if(local.policy.scope==='global'||local.project_id===this.projectId)ids.add(local.draft_id);
    if(ids.size){const recover=button(`${ids.size}${drafts.next_before?'+':''} unfinished ${ids.size===1?'draft':'drafts'} · Review and recover`,()=>this.recover(),'quiet glossary-recovery-link');recover.dataset.recovery='true';this.content.prepend(recover);}
  }
  private section(label:string,actions:HTMLElement[]=[]){const node=el('section','glossary-section pane-section'),heading=el('div','glossary-section-heading pane-section-header');heading.append(el('h3','pane-section-label',label));const tools=el('div','glossary-tools');tools.role='group';tools.setAttribute('aria-label',label+' actions');tools.append(...actions);heading.append(tools);node.append(heading);return node;}
  private disclosure(label:string,body:HTMLElement){
    const box=el('div','glossary-disclosure'),toggle=button(label,()=>{const open=!panel.open;toggle.setAttribute('aria-expanded',String(open));return panel.set(open);},'quiet disclosure-toggle glossary-disclosure-toggle');
    const panel=new PairDisclosure('glossary-details-'+operation());toggle.setAttribute('aria-label',label);toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls',panel.node.id);panel.content.append(body);box.append(toggle,panel.node);return {box,panel,toggle};
  }
  private render(){
    const banner=this.content.querySelector('[data-recovery]');this.content.replaceChildren();if(banner)this.content.append(banner);
    const create=iconButton('plus','New glossary collection',()=>this.create());
    const manage=this.section('Collection',[create]);
    const menu=select([],this.collection);menu.setAttribute('aria-label','Glossary collection');
    for(const [kind,label] of [['glossary','Your glossary collections'],['padma','Padma reference collections']] as const){
      const group=el('optgroup');group.label=label;
      for(const c of this.data.collections.filter(c=>c.kind===kind)){const option=el('option','',c.name+(c.active?'':' · retired')+(c.kind==='padma'?' · reference'+(c.installed?'':' · not downloaded'):''));option.value=c.id;option.disabled=!c.active;group.append(option);}menu.append(group);
    }
    if(!this.collection){const placeholder=el('option','','Choose a glossary');placeholder.value='';menu.prepend(placeholder);}menu.value=this.collection;
    menu.onchange=()=>void(async()=>{
      const chosen=this.data.collections.find(c=>c.id===menu.value);if(!chosen)return;menu.disabled=true;this.changingCollection=true;
      const controls=[...this.content.querySelectorAll<HTMLButtonElement|HTMLInputElement|HTMLTextAreaElement|HTMLSelectElement>('button,input,textarea,select')].filter(control=>control!==menu&&!control.closest('.glossary-search-row')),disabled=controls.map(control=>control.disabled);controls.forEach(control=>control.disabled=true);
      try{await flushPolicies();if(chosen.kind==='glossary'&&chosen.editable&&chosen.scope!=='edition'){
        const result=await api<{selected_id:string;selection_version:number}>(this.endpoint,'PUT',{expected_version:this.data.selection_version,collection_id:chosen.id});Object.assign(this.data,result);
      }if(!this.root.isConnected)return;this.collection=chosen.id;this.ticket++;this.render();}
      catch(error){menu.value=this.collection;report(error);}finally{this.changingCollection=false;menu.disabled=false;controls.forEach((control,index)=>control.disabled=disabled[index]);this.quickState?.();}
    })();
    manage.append(menu);
    const current=this.current;
    manage.append(el('p','glossary-collection-state muted',!current?'Create a collection to start.':current.kind==='padma'?'Padma reference · read-only'+(current.installed?'':' · not downloaded'):current.id===this.data.selected_id?'In use for this project · '+(current.count??0)+(current.count===1?' word':' words'):current.editable?'Collection for this translation edition':'From another project · browse or copy'));
    if(current?.kind==='glossary'&&current.editable){
      const table=iconButton('table','Edit collection',()=>this.actions.table(current.id));table.classList.add('glossary-edit-collection');table.setAttribute('aria-pressed','false');
      table.append(el('span','','Edit table'));const open=el('div','glossary-table-launch');open.append(table,el('small','muted','All eight columns · autosaved'));manage.append(open);
      table.dataset.tooltip='Edit glossary table';
      if(current.incomplete)manage.append(button(`${current.incomplete} unfinished rows · Continue in table`,()=>this.actions.table(current.id),'quiet glossary-recovery-link'));
    }else if(current?.kind==='padma'){
      const references=el('div','glossary-tools');references.role='group';references.setAttribute('aria-label','Reference collection actions');
      if(!current.installed){
        const download=iconButton('download','Download '+current.name,async()=>{
          download.disabled=true;
          try{await api('/dictionaries/install','POST',{catalog_id:current.catalog_id,labels:[current.id.slice(6)]});await this.actions.dictionaries();}
          finally{download.disabled=false;}
        });references.append(download,el('span','muted','Download for lookup'));
      }
      references.append(iconButton('research','Manage Padma reference collections',this.actions.dictionaries));
      manage.append(references,el('p','muted glossary-reference-note',`Your project still uses ${this.data.collections.find(c=>c.id===this.data.selected_id)?.name??'no glossary'}. Reference definitions are not enforced; copy a word into your glossary to use a chosen rendering.`));
    }
    this.quickState=null;this.content.append(manage);
    if(current?.kind==='glossary'&&current.editable)this.quickEntry();
    this.searchSection();this.advancedSection();
    if(current)void this.search().catch(report);
  }
  private quickEntry(){
    let quick:Quick={cells:Array(8).fill('')};try{quick=JSON.parse(recoveryStorage.getItem(this.quickKey)??'null')??quick;}catch{/* Preserve unreadable recovery outside this form. */}
    if(!Array.isArray(quick.cells)||quick.cells.length!==8)quick={cells:Array(8).fill('')};
    const key=this.quickKey,collection=this.collection,section=this.section('Add a word'),form=el('form','glossary-quick-form'),note=el('p','muted glossary-quick-status');
    const controls:(HTMLInputElement|HTMLTextAreaElement)[]=[];let composing=false;
    const retain=()=>{try{recoveryStorage.setItem(key,JSON.stringify(quick));}catch{note.textContent='This word cannot be kept in browser recovery. Add it before leaving.';}};
    const add=iconButton('plus','Add word',()=>submit());add.classList.add('glossary-add-word');
    const state=()=>{add.disabled=this.quickBusy||this.changingCollection||composing||!quick.attempt&&(!quick.cells[0].trim()||!quick.cells[1].trim());};this.quickState=state;
    bindFormRecovery<Quick>(form,key,({value,message})=>{
      quick=structuredClone(value);
      if(composing)quick.cells=controls.map(c=>c.value);
      else controls.forEach((c,i)=>{if(c.value!==quick.cells[i])c.value=quick.cells[i];});
      note.textContent=message;state();
    });
    for(let i=0;i<8;i++){
      const control=i<2?input(quick.cells[i],i===0?'བོད་ཡིག':'English rendering'):el('textarea');control.value=quick.cells[i];controls.push(control);
      if(i===0)control.lang='bo';control.setAttribute('aria-label',glossaryColumns[i]);
      control.addEventListener('compositionstart',()=>{composing=true;beginPolicyComposition(control);state();});
      control.addEventListener('compositionend',()=>{composing=false;quick.cells[i]=control.value;retain();endPolicyComposition(control);state();});
      control.addEventListener('input',()=>{if(!composing){quick.cells[i]=control.value;retain();note.textContent=quick.attempt?'An earlier addition needs confirmation. Retry Add word.':quick.cells.some(v=>v)?'Press Enter or + to add this word.':'';state();}});
    }
    const fields=el('div','glossary-quick-fields');fields.append(field('Tibetan',controls[0]),field('English',controls[1]),add);
    const extra=el('div','glossary-extra-fields');for(let i=2;i<8;i++)extra.append(field(glossaryColumns[i],controls[i]));
    const details=this.disclosure('More word details',extra);form.append(fields,details.box,note);section.append(form);this.content.append(section);
    const submit=async()=>{
      if(this.quickBusy||this.changingCollection||composing||!quick.attempt&&(!quick.cells[0].trim()||!quick.cells[1].trim()))return;
      this.quickBusy=true;state();note.textContent='Adding word…';
      quick.attempt??={operation_id:operation(),client_id:clientId,language:'en',patches:[{entry_id:operation(),before:null,after:[...quick.cells],after_id:null}]};retain();
      const attempted=quick.attempt;
      try{const result=await api<{rows:unknown[]}>(`/policies/${collection}/table`,'PATCH',attempted,attempted.operation_id);
        settleFormRecovery<Quick>(key,q=>q.attempt?.operation_id===attempted.operation_id,q=>{
          const next=structuredClone(q);if(JSON.stringify(next.cells)===JSON.stringify(attempted.patches[0].after))next.cells=Array(8).fill('');delete next.attempt;return next;
        },'Word added · saved');if(this.current?.id===collection){this.current.count=result.rows.length;const line=this.content.querySelector('.glossary-collection-state');if(line)line.textContent='In use for this project · '+result.rows.length+(result.rows.length===1?' word':' words');}
        if(form.isConnected){controls[0].focus({preventScroll:true});await this.search();}
      }catch(error){if(error instanceof ApiError&&error.status>=400&&error.status<500&&![408,409,429].includes(error.status)){settleFormRecovery<Quick>(key,q=>q.attempt?.operation_id===attempted.operation_id,q=>{const next=structuredClone(q);delete next.attempt;return next;},'Word not added. Check the fields and try again.');}else note.textContent='Not confirmed yet. Retry Add word; the same addition will not be duplicated.';report(error);}
      finally{this.quickBusy=false;state();this.quickState?.();}
    };
    form.onsubmit=event=>{event.preventDefault();void submit();};form.onkeydown=event=>{if(event.key==='Enter'&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&!(event.target instanceof HTMLTextAreaElement)){event.preventDefault();if(!event.isComposing&&!composing){if(event.target===controls[0]&&!quick.cells[1].trim())controls[1].focus();else void submit();}}};
    if(quick.attempt)note.textContent='An earlier addition needs confirmation. Retry Add word.';state();
  }
  private searchSection(){
    const section=this.section('Find a word'),row=el('div','glossary-search-row');
    const query=input(this.query,'Tibetan, English, or a note…');query.type='search';query.setAttribute('aria-label','Search glossary words');
    const scope=select([{value:'current',label:'This collection'},{value:'all',label:'All collections'}],this.across?'all':'current');scope.setAttribute('aria-label','Search in');
    const update=()=>{this.query=query.value;this.across=scope.value==='all';clearTimeout(this.timer);this.ticket++;this.results.inert=true;this.timer=window.setTimeout(()=>void this.search().catch(report),180);};
    query.oninput=update;scope.onchange=update;query.onkeydown=event=>{if(event.key==='Enter'&&!event.isComposing){clearTimeout(this.timer);void this.search().catch(report);}};
    row.append(query,scope);this.results=el('div','glossary-results');this.resultStatus=el('p','muted glossary-search-status');this.resultStatus.role='status';section.append(row,this.resultStatus,this.results);this.content.append(section);
  }
  private async search(offset=0){
    const ticket=++this.ticket,collection=this.across?'all':this.collection,results=this.results,status=this.resultStatus;
    if(!collection||this.across&&!this.query.trim()){results.replaceChildren();results.inert=false;status.textContent=this.across?'Search all your glossaries and downloaded Padma references.':'';return;}
    results.inert=true;status.textContent='Searching…';
    try{const page=await api<Results>(`${this.endpoint}/search?`+new URLSearchParams({edition_id:this.edition.translation_edition_id,query:this.query,collection,offset:String(offset)}));
      if(ticket!==this.ticket||!results.isConnected)return;
      results.replaceChildren();status.textContent=`${page.total} ${page.total===1?'word':'words'}${this.query?' found':''}`;
      for(const match of page.entries){
        const card=el('article','glossary-word');card.dataset.entry=match.entry_id;
        const actions=el('div','glossary-tools');actions.role='group';actions.setAttribute('aria-label','Word actions');
        if(match.kind==='glossary'){
          const title=el('div','glossary-word-title');title.append(el('span','tibetan',match.cells![0]||'Unfinished Tibetan'),el('span','glossary-english',match.cells![1]||'English not entered'));card.append(title,el('small','muted',match.collection_name));
          if(match.cells![2])card.append(el('p','glossary-word-excerpt',match.cells![2]));
          if(match.editable)actions.append(iconButton('table','Edit word in table',()=>this.actions.table(match.collection_id,match.entry_id)));
        }else{card.append(dictionaryEntry(match as DictionaryEntry));}
        actions.append(iconButton('copy',match.kind==='padma'?'Use as a starting point in my glossary':'Copy word to selected glossary',()=>this.copyWord(match)));card.append(actions);results.append(card);
      }
      if(!page.entries.length)results.append(el('p','muted glossary-empty','No matching words in the available collections.'));
      if(page.unavailable.length)results.append(button(`${page.unavailable.length} Padma reference collections unavailable · Manage downloads`,()=>this.actions.dictionaries(),'quiet glossary-recovery-link'));
      const navigation=el('div','glossary-tools');navigation.setAttribute('aria-label','Search result pages');
      if(offset)navigation.append(iconButton('previous','Previous glossary results',()=>this.search(Math.max(0,offset-30))));
      if(page.next_offset!==null)navigation.append(iconButton('next','More glossary results',()=>this.search(page.next_offset!)));results.append(navigation);
    }catch(error){if(ticket===this.ticket){status.textContent='Search did not complete.';results.replaceChildren(button('Retry glossary search',()=>this.search(),'quiet'));}report(error);}
    finally{if(ticket===this.ticket)results.inert=false;}
  }
  private copyWord(match:Match){
    const destination=this.data.collections.find(c=>c.id===this.data.selected_id&&c.editable&&c.kind==='glossary');
    if(!destination){void this.create();return;}
    const key=`kanava-glossary-quick:${this.library}:${clientId}:${destination.id}`;
    const old=JSON.parse(recoveryStorage.getItem(key)??'null') as Quick|null;
    if(old?.attempt||old?.cells.some(v=>v)){report(new Error('Finish the word already in quick entry before copying another.'));this.collection=destination.id;this.render();return;}
    const cells=match.cells?[...match.cells]:[match.headword??'','',new DOMParser().parseFromString(match.description??'','text/html').body.textContent??'','','','',`${match.collection_name} · entry ${match.entry_number} · ${match.data_revision}\nSource SHA-256: ${match.data_sha256}`,'Choose and verify the English rendering.'];
    recoveryStorage.setItem(key,JSON.stringify({cells}));this.collection=destination.id;this.render();
    this.content.querySelector<HTMLInputElement>('.glossary-quick-fields input[aria-label="English"]')?.focus({preventScroll:true});
  }
  private advancedSection(){
    const body=el('div','glossary-advanced-content');
    const collection=this.section('Collection management',[
      iconButton('copy','Duplicate glossary collection',()=>this.create(true)),
      iconButton('download','Export glossary CSV',()=>this.export()),
      iconButton('upload','Import glossary collection',async()=>{const pane=await this.ensureLegacy();await pane.openImport();}),
    ]);
    const history=this.section('History and recovery',[
      iconButton('history','Glossary revision history',async()=>{const pane=await this.ensureLegacy();await pane.openHistory(this.collection);}),
      iconButton('undo','Recover unfinished glossary drafts',()=>this.recover()),
    ]);
    body.append(collection,history);
    const compatibility=el('details','glossary-compatibility');compatibility.append(el('summary','','Collection settings & earlier drafts'),this.legacyRoot);
    compatibility.addEventListener('toggle',()=>{if(compatibility.open)void this.ensureLegacy().catch(report);});body.append(compatibility);
    const advanced=this.disclosure('Advanced',body);advanced.box.classList.add('glossary-advanced');this.advanced=advanced.panel;this.content.append(advanced.box);
  }
  private async ensureLegacy(){
    if(this.legacyFlight)return this.legacyFlight;if(!this.legacyPane){this.legacyFlight=this.actions.legacy(this.legacyRoot);try{this.legacyPane=await this.legacyFlight;}finally{this.legacyFlight=null;}}
    return this.legacyPane;
  }
  async showLegacy(){const toggle=this.content.querySelector<HTMLElement>('.glossary-advanced>.glossary-disclosure-toggle');toggle?.setAttribute('aria-expanded','true');await this.advanced.set(true);const details=this.content.querySelector<HTMLDetailsElement>('.glossary-compatibility');if(details)details.open=true;await this.ensureLegacy();}
  private async recover(){
    const toggle=this.content.querySelector<HTMLElement>('.glossary-advanced>.glossary-disclosure-toggle');toggle?.setAttribute('aria-expanded','true');await this.advanced.set(true);
    const details=this.content.querySelector<HTMLDetailsElement>('.glossary-compatibility');if(details)details.open=true;
    const pane=await this.ensureLegacy();await pane.openRecovery();
  }
  private async refresh(){this.ticket++;this.legacyPane=null;this.data=await api<Overview>(`${this.endpoint}?edition_id=${this.edition.translation_edition_id}`);if(this.root.isConnected){if(!this.data.collections.some(c=>c.id===this.collection))this.collection=this.data.selected_id??'';this.render();}}
  private async export(){
    if(this.current?.kind!=='glossary')return;
    const table=await api<{rows:{entry_id:string;cells:string[]}[]}>(`/policies/${this.collection}/table`);
    const url=URL.createObjectURL(new Blob([csvText(table.rows)],{type:'text/csv;charset=utf-8'}));const link=el('a');link.href=url;link.download=this.current.name+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  private async create(duplicate=false){
    if(duplicate&&this.current?.kind!=='glossary')return;
    const modal=dialog(duplicate?'Duplicate glossary':'New glossary collection');
    const source=duplicate?this.collection:null,name=input(duplicate?this.current!.name+' copy':'','Collection name');
    const operationId=operation();let submitted:Record<string,unknown>|null=null;
    modal.append(field('Glossary name',name),el('p','muted','This collection will be used for this project. Its terms guide translation; your text is not rewritten.'));
    const submit=button(duplicate?'Duplicate and use':'Create and use',async()=>{
      if(!name.value.trim())throw new Error('Give this glossary a name.');submit.disabled=true;name.disabled=true;
      submitted??={name:name.value,source_id:source,expected_selection_version:this.data.selection_version};
      try{
        const result=await api<{selected_id:string;selection_version:number}>(this.endpoint+'/collections','POST',submitted,operationId);
        Object.assign(this.data,result);this.collection=result.selected_id;await this.refresh();modal.close();
      }catch(error){
        if(error instanceof ApiError&&error.status>=400&&error.status<500&&![408,429].includes(error.status)){submitted=null;name.disabled=false;}
        throw error;
      }finally{submit.disabled=false;}
    },'primary');modal.append(submit);name.focus();
  }
  private helpText(){
    this.help.id='glossary-help-'+operation();this.root.closest('.fullscreen-view')?.querySelector('.glossary-info')?.setAttribute('aria-controls',this.help.id);
    this.help.append(el('h3','','Your translation vocabulary'),el('p','','A glossary records how you want Tibetan words and expressions rendered in English. It is a set of your translation decisions—not the list of texts in Library.'));
    for(const [heading,text] of [
      ['Choose once for the project','Select a glossary in the collection dropdown. Your choice is saved for this project, across its translations. Choosing a different glossary changes the terminology used for future translation and review; it does not rewrite existing text or mark passages Ready. Older edition-specific overrides remain available in Advanced.'],
      ['Add a word quickly','Enter Tibetan and English, then press Enter or the plus icon. The word is saved immediately. The other six columns are optional and live under More word details. Unsubmitted quick-entry text is kept in this browser until you add it.'],
      ['Work in the table','The table icon opens all eight glossary columns across the editor area. Edits autosave. Paste as many rows as needed; additional rows are created. The × returns to your text. Incomplete rows are saved, but do not guide translation until Tibetan and English are filled.'],
      ['Find words across collections','Search this collection or choose All collections. Results include your saved glossaries and downloaded Padma references, with the source named for each result. The row icon opens the exact word in its table.'],
      ['Padma is reference material','Padma collections appear in the same chooser as read-only references. Browsing one does not replace your project glossary or make all dictionary definitions mandatory. Download a missing source from Dictionaries. Copy a useful entry into quick entry, choose the English rendering, then add it to your glossary.'],
      ['Recover earlier work','The recovery link opens unfinished drafts for inspection. Nothing is discarded or applied just by opening it. Blank Tibetan or English fields can continue in the table; they no longer block the rest of a collection. Revision history and earlier settings stay in Advanced.'],
    ])this.help.append(el('h4','',heading),el('p','',text));
    this.help.append(button('Back to glossary',()=>this.toggleHelp(false),'quiet'));
  }
  private async toggleHelp(show=!this.helpOpen){
    this.helpOpen=show;
    const sequence=++this.helpSequence,from=show?this.content:this.help,to=show?this.help:this.content;
    const host=this.root.closest<HTMLElement>('.pane-body');if(show)this.helpScroll=host?.scrollTop??0;from.inert=true;
    const control=this.root.closest('.fullscreen-view')?.querySelector<HTMLElement>('.glossary-info');
    control?.setAttribute('aria-pressed',String(show));control?.setAttribute('aria-expanded',String(show));if(control)control.dataset.tooltip=show?'Back to glossary':'About Glossary';
    await from.animate({opacity:[1,0]},motion('fast')).finished;
    if(sequence!==this.helpSequence||!this.root.isConnected)return;from.hidden=true;to.hidden=false;to.inert=false;if(host)host.scrollTop=show?0:this.helpScroll;
    to.animate({opacity:[0,1]},motion('fast'));
  }
}
