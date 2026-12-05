import {api, button, el, input, report, retryRead} from './client';
import {timestamp} from './dates';
import {describe, type EditionProgress, type TextStatus} from './processing_status';
import type {Project} from './types';
import {iconButton} from './navigation_icons';
import {ProjectReady} from './project_ready';
interface Page {entries:Project[];total:number;next_offset:number|null}
/** One edition of a text with passages that are yours to settle (GET /api/library/waiting). */
interface Waiting {project_id:string;title:string;title_en:string|null;translation_edition_id:string;edition_name:string;target_language:string;count:number;segment_id:number}
interface Place extends TextStatus {place:{translation_edition_id:string|null;view:'editor'|'reader';segment_id:number|null}}
export interface LibraryHost {
  /** Opens a text where the translator left it. */
  open(id:string,reopen?:boolean):Promise<void>;
  /** Restores native focus after a successful import closes its nested dialogs. */
  focusOpened?():void;
  /** Starts a new project. */
  create():unknown;
  /** Opens one project's settings. */
  settings(id:string):unknown;
  /** Opens a text at a passage in an edition: where the Waiting for you band sends the translator. */
  openPassage?(project:string,edition:string,segment:number):Promise<void>;
  /** Texts opened most recently first, for the Continue card. */
  recent():string[];
}
const short=(name:string)=>/^(readable|word) translation$/i.test(name)?name.split(' ')[0]:name;
const tibetan=(text:string)=>/[ༀ-࿿]/u.test(text);

/** The Library as a desk (H3): a Continue card for the text last worked on, then every text with both
 * titles, each edition's progress, when it was last edited, and what its processing is doing. Metadata
 * and text are searched locally; only a bounded result page is rendered, and its summaries arrive in one request. */
export class LibraryBrowser {
  private search=input('','Search projects by title, author or text…');private list=el('nav','library-texts');private continued=el('section','library-continue');private waiting=el('section','library-waiting');
  private count=el('p','library-count muted');private footer=el('div','library-paging');private ticket=0;private timer=0;private selecting=false;
  private readonly approvals = new WeakMap<HTMLElement, ProjectReady>();
  private refreshTimer = 0;
  private refreshing = false;
  constructor(private root:HTMLElement,private current:string|null,private host:LibraryHost) {}
  async mount() {
    this.search.type='search';this.search.setAttribute('aria-label','Search projects');this.search.autocomplete='off';
    this.list.setAttribute('aria-label','Projects');this.count.setAttribute('role','status');this.continued.setAttribute('aria-label','Continue');this.continued.hidden=true;this.waiting.setAttribute('aria-label','Waiting for you');this.waiting.hidden=true;
    const find=el('div','library-find');find.append(this.search);
    this.root.classList.add('library-browser');this.root.replaceChildren(this.waiting,this.continued,find,this.count,this.list,this.footer);
    // The day starts with what is yours to settle, across every text (coherence review Q10).
    void this.loadWaiting().catch(report);
    this.search.oninput=()=>{clearTimeout(this.timer);this.ticket++;this.list.inert=true;this.footer.replaceChildren();this.footer.inert=true;this.root.setAttribute('aria-busy','true');this.timer=window.setTimeout(()=>void this.load().catch(report),180);};
    this.search.onkeydown=event=>{if(event.isComposing)return;if(event.key==='ArrowDown'){event.preventDefault();this.list.querySelector<HTMLButtonElement>('.project-link')?.focus();}else if(event.key==='Enter'){event.preventDefault();clearTimeout(this.timer);const query=this.search.value;void this.load().then(()=>{if(this.search.value===query&&!this.list.inert&&this.root.isConnected)this.list.querySelector<HTMLButtonElement>('.project-link')?.click();}).catch(report);}};
    this.list.onkeydown=event=>{const choices=[...this.list.querySelectorAll<HTMLButtonElement>('.project-link')];const at=choices.indexOf(document.activeElement as HTMLButtonElement);if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();const next=at+(event.key==='ArrowDown'?1:-1);if(next<0)this.search.focus();else choices[Math.min(next,choices.length-1)]?.focus();}else if(event.key==='Home'||event.key==='End'){event.preventDefault();choices[event.key==='Home'?0:choices.length-1]?.focus();}};
    await this.load();
    if (this.root.isConnected) this.refreshTimer = window.setInterval(() => {
      if (!this.root.isConnected) {this.dispose(); return;}
      if (!document.hidden && !this.list.inert && !this.root.closest('[inert]')) void this.refreshSummaries();
    }, 15000);
  }
  focus() {this.search.focus({preventScroll:true});}
  /** Waiting for you: each text and edition with passages whose findings are yours and that are not Ready, the most
   * recently active first; choosing one opens its first such passage. */
  private async loadWaiting() {
    if(!this.host.openPassage)return;
    const result=await retryRead<{texts:Waiting[];complete:boolean}>('/library/waiting');if(!this.root.isConnected)return;
    const rows=el('div','library-waiting-list');
    for(const item of result.texts.slice(0,8)){
      const choice=button('',()=>this.host.openPassage!(item.project_id,item.translation_edition_id,item.segment_id),'library-waiting-text');
      const title=el('span','library-waiting-title',item.title);if(tibetan(item.title))title.lang='bo';
      const detail=el('span','library-waiting-detail',[item.title_en,`${short(item.edition_name)} · ${item.target_language}`,`${item.count} ${item.count===1?'passage waits':'passages wait'} for you`].filter(Boolean).join(' · '));
      choice.append(title,detail);choice.setAttribute('aria-label',`${item.title}, ${short(item.edition_name)}: ${item.count} ${item.count===1?'passage waits':'passages wait'} for you`);rows.append(choice);
    }
    const heading=el('p','eyebrow','Waiting for you');
    this.waiting.replaceChildren(heading,rows);this.waiting.dataset.empty=String(!result.texts.length);this.waiting.hidden=!result.texts.length||!!this.search.value;
  }
  private async choose(control:HTMLButtonElement,id:string) {
    if(this.selecting)return;this.selecting=true;control.setAttribute('aria-busy','true');
    try{await this.host.open(id);}finally{this.selecting=false;control.removeAttribute('aria-busy');}
  }
  private async load(offset=0) {
    const ticket=++this.ticket,query=this.search.value;this.root.setAttribute('aria-busy','true');this.list.inert=true;this.footer.inert=true;
    // A search shows only what it finds.
    this.continued.hidden=!!query||!this.continued.childElementCount;this.waiting.hidden=!!query||this.waiting.dataset.empty!=='false';
    try {
      const result=await retryRead<Page>('/library?'+new URLSearchParams({query,offset:String(offset),limit:'40'}));
      if(ticket!==this.ticket||!this.root.isConnected)return;
      if(!offset)this.list.replaceChildren();this.footer.replaceChildren();
      this.count.textContent=`${result.total} ${result.total===1?'project':'projects'}${query?' found':''}`;
      const entries=new Map<string,HTMLElement>();
      for(const project of result.entries) {
        const choice=button('',()=>this.choose(choice,project.project_id),'project-link library-text'+(project.project_id===this.current?' selected':''));
        choice.dataset.project=project.project_id;choice.setAttribute('aria-label',project.title+(project.author?' · '+project.author:''));if(project.project_id===this.current)choice.setAttribute('aria-current','page');
        const names=el('span','library-names'),title=el('span','project-title',project.title);title.id=`library-title-${project.project_id}`;if(tibetan(project.title))title.lang='bo';
        names.append(title);if(project.author){const author=el('small','library-author muted',project.author);if(tibetan(project.author))author.lang='bo';names.append(author);}
        if(project.description)names.append(el('small','library-description muted',project.description));
        if(project.shared_by)names.append(el('small','library-author muted',`Shared by ${project.shared_by}`));
        const state=el('span','library-state');state.id=`library-state-${project.project_id}`;choice.setAttribute('aria-describedby',state.id);
        choice.append(names,state);
        // Each project's settings are one step away, beside it.
        const row=el('div','library-row'),settings=iconButton('settings','Project settings',()=>{void this.host.settings(project.project_id);});settings.classList.add('library-settings');settings.setAttribute('aria-describedby',title.id);
        const approval = new ProjectReady(project.project_id, () => this.summarise(new Map([[project.project_id, choice]]), this.ticket, false));
        this.approvals.set(choice, approval);
        row.append(choice, approval.root, settings);this.list.append(row);entries.set(project.project_id,choice);
      }
      if(!result.total)this.list.append(el('p','library-empty muted',query?'No projects match this search. Try a title, author, or a phrase from the source or translation.':'No projects yet. Select New project to start one.'));
      if(result.next_offset!==null)this.footer.append(button('More projects',()=>this.load(result.next_offset!),'quiet'));
      void this.summarise(entries,ticket,!offset&&!query).catch(()=>{});
    } catch(error) {
      if(ticket!==this.ticket||!this.root.isConnected)return;
      this.list.replaceChildren();this.count.textContent=error instanceof Error?error.message:'Library could not load.';this.footer.replaceChildren(button('Retry library',()=>this.load(),'quiet'));
    } finally {if(ticket===this.ticket){this.root.removeAttribute('aria-busy');this.list.inert=false;this.footer.inert=false;}}
  }
  private async refreshSummaries() {
    if (this.refreshing) return;
    this.refreshing = true;
    const ticket = this.ticket;
    const entries = [...this.list.querySelectorAll<HTMLElement>('.project-link[data-project]')];
    try {
      for (let offset = 0; offset < entries.length && ticket === this.ticket; offset += 40) {
        await this.summarise(new Map(entries.slice(offset, offset + 40).map(entry => [entry.dataset.project!, entry])), ticket, false);
      }
    } catch { /* The next refresh can read the desk again. */ }
    finally { this.refreshing = false; }
  }
  /** Each entry's English title, progress per edition, last edit and processing, and the Continue card on the first page. */
  private async summarise(entries:Map<string,HTMLElement>,ticket:number,first:boolean) {
    if(ticket!==this.ticket||!this.root.isConnected)return;
    if(!entries.size){if(first)this.continued.hidden=true;return;}
    const {projects}=await api<{projects:Record<string,TextStatus>}>('/library/desk?'+new URLSearchParams({ids:[...entries.keys()].join(',')}));
    if(ticket!==this.ticket||!this.root.isConnected)return;
    for (const [id, entry] of entries) {
      const summary = projects[id];
      if (!summary || !entry.isConnected) continue;
      this.describe(entry, summary);
      this.approvals.get(entry)?.update(summary.project_ready);
    }
    if(!first)return;
    // The text last opened here, or else the one last edited.
    const recent=this.host.recent().find(id=>id in projects)??this.host.recent()[0]??Object.values(projects).filter(item=>item.last_edited_at).sort((a,b)=>b.last_edited_at!.localeCompare(a.last_edited_at!))[0]?.project_id;
    if(!recent){this.continued.hidden=true;return;}
    const place=await api<Place>(`/projects/${recent}/place`).catch(()=>null);
    if(ticket!==this.ticket||!this.root.isConnected||!place)return;
    this.renderContinue(place);
  }
  private describe(entry:HTMLElement,summary:TextStatus) {
    const names=entry.querySelector('.library-names')!,state=entry.querySelector<HTMLElement>('.library-state')!;
    names.querySelector('.library-english')?.remove();
    if(summary.english_title)names.querySelector('.project-title')!.after(el('span','library-english',summary.english_title));
    const editions=el('span','library-editions');for(const edition of summary.editions)editions.append(this.progress(edition));
    const meta=el('span','library-meta'),{text,tone}=describe(summary.processing),status=el('span','library-status',text);status.dataset.tone=tone;status.prepend(el('span','chip-dot'));
    meta.append(status);if(summary.last_edited_at){const edited=el('span','library-edited','Edited ');edited.append(timestamp(summary.last_edited_at));meta.append(edited);}
    state.replaceChildren(editions,meta);
  }
  private progress(edition:EditionProgress) {
    const line=el('span','library-edition'),total=edition.total??0;
    line.append(el('span','library-edition-name',`${short(edition.name)} · ${edition.target_language}`));
    if(total){const meter=el('progress','library-meter');meter.max=total;meter.value=edition.ready;meter.setAttribute('aria-hidden','true');line.append(meter,el('span','library-ready',`${edition.ready} / ${total} Ready`));}
    else line.append(el('span','library-ready muted','No passages yet'));
    return line;
  }
  /** Where the translator left off: the passage, the edition, and when the text was last edited. */
  private renderContinue(place:Place) {
    const edition=place.editions.find(item=>item.translation_edition_id===place.place.translation_edition_id)??place.editions[0];
    const card=button('',()=>this.choose(card,place.project_id),'continue-card');card.dataset.project=place.project_id;
    const title=el('span','project-title',place.title);if(tibetan(place.title))title.lang='bo';card.append(title);
    if(place.english_title)card.append(el('span','library-english',place.english_title));
    const where=el('span','continue-place'),parts:string[]=[];
    if(edition?.total&&place.place.segment_id)parts.push(`Passage ${place.place.segment_id} of ${edition.total}`);else if(edition?.total)parts.push(`${edition.total} passages`);
    if(edition)parts.push(`${short(edition.name)} · ${edition.target_language}`);
    where.append(parts.join(' · '));if(place.last_edited_at){where.append(parts.length?' · ':'');where.append(timestamp(place.last_edited_at));}
    card.append(where);card.setAttribute('aria-label',`Continue ${place.title}${parts.length?' · '+parts.join(' · '):''}`);
    this.continued.replaceChildren(el('p','eyebrow','Continue'),card);this.continued.hidden=!!this.search.value;
  }
  dispose() {this.ticket++;clearTimeout(this.timer);clearInterval(this.refreshTimer);}
}
