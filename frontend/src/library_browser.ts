import {api, button, el, input, report} from './client';
import type {Project} from './types';
interface Page {entries:Project[];total:number;next_offset:number|null}
/** Metadata and text are searched locally. Only a bounded result page is rendered. */
export class LibraryBrowser {
  private search=input('','Search titles, authors, or text…');private list=el('nav','library-texts');
  private count=el('p','library-count muted');private footer=el('div','library-paging');private ticket=0;private timer=0;private selecting=false;
  constructor(private root:HTMLElement,private current:string|null,private open:(id:string)=>Promise<void>) {}
  async mount() {
    this.search.type='search';this.search.setAttribute('aria-label','Search projects');this.search.autocomplete='off';
    this.list.setAttribute('aria-label','Texts');this.count.setAttribute('role','status');
    this.root.classList.add('library-browser');this.root.replaceChildren(this.search,this.count,this.list,this.footer);
    this.search.oninput=()=>{clearTimeout(this.timer);this.ticket++;this.list.inert=true;this.footer.replaceChildren();this.footer.inert=true;this.root.setAttribute('aria-busy','true');this.timer=window.setTimeout(()=>void this.load().catch(report),180);};
    this.search.onkeydown=event=>{if(event.isComposing)return;if(event.key==='ArrowDown'){event.preventDefault();this.list.querySelector<HTMLButtonElement>('button')?.focus();}else if(event.key==='Enter'){event.preventDefault();clearTimeout(this.timer);const query=this.search.value;void this.load().then(()=>{if(this.search.value===query&&!this.list.inert&&this.root.isConnected)this.list.querySelector<HTMLButtonElement>('button')?.click();}).catch(report);}};
    this.list.onkeydown=event=>{const choices=[...this.list.querySelectorAll<HTMLButtonElement>('button')];const at=choices.indexOf(document.activeElement as HTMLButtonElement);if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();const next=at+(event.key==='ArrowDown'?1:-1);if(next<0)this.search.focus();else choices[Math.min(next,choices.length-1)]?.focus();}else if(event.key==='Home'||event.key==='End'){event.preventDefault();choices[event.key==='Home'?0:choices.length-1]?.focus();}};
    await this.load();
  }
  focus() {this.search.focus({preventScroll:true});}
  private async load(offset=0) {
    const ticket=++this.ticket,query=this.search.value;this.root.setAttribute('aria-busy','true');this.list.inert=true;this.footer.inert=true;
    try {
      const result=await api<Page>('/library?'+new URLSearchParams({query,offset:String(offset),limit:'40'}));
      if(ticket!==this.ticket||!this.root.isConnected)return;
      if(!offset)this.list.replaceChildren();this.footer.replaceChildren();
      this.count.textContent=`${result.total} ${result.total===1?'text':'texts'}${query?' found':''}`;
      for(const project of result.entries) {
        const choice=button('',async()=>{if(this.selecting)return;this.selecting=true;choice.setAttribute('aria-busy','true');try{await this.open(project.project_id);}finally{this.selecting=false;choice.removeAttribute('aria-busy');}},'project-link library-text'+(project.project_id===this.current?' selected':''));
        choice.dataset.project=project.project_id;choice.setAttribute('aria-label',project.title+(project.author?' · '+project.author:''));if(project.project_id===this.current)choice.setAttribute('aria-current','page');
        choice.append(el('span','project-title',project.title),el('small','muted',project.author||'Translation project'));
        if(project.description)choice.append(el('small','library-description muted',project.description));
        this.list.append(choice);
      }
      if(!result.total)this.list.append(el('p','library-empty muted',query?'No texts match this search. Try a title, author, or a phrase from the source or translation.':'Your library is empty. Use the plus button above to add a Tibetan text.'));
      if(result.next_offset!==null)this.footer.append(button('More texts',()=>this.load(result.next_offset!),'quiet'));
    } catch(error) {
      if(ticket!==this.ticket||!this.root.isConnected)return;
      this.list.replaceChildren();this.count.textContent=error instanceof Error?error.message:'Library could not load.';this.footer.replaceChildren(button('Retry library',()=>this.load(),'quiet'));
    } finally {if(ticket===this.ticket){this.root.removeAttribute('aria-busy');this.list.inert=false;this.footer.inert=false;}}
  }
  dispose() {this.ticket++;clearTimeout(this.timer);}
}
