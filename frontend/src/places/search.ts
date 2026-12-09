import type {Workbench, PlaceView} from '../main';
import {ProjectSearch} from '../project_search';

// Project search. Its code loads when Project search first opens (#438).
export async function searchPlace(this: Workbench, body: HTMLElement, view: PlaceView) {
  const search = new ProjectSearch(
    this.project!.project.project_id,
    this.projectQuery,
    match => this.navigateProjectMatch(match),
    state => {
      this.projectQuery = state;
    }
  );
  this.projectSearch = search;
  view.dispose = () => {
    search.dispose();
    if (this.projectSearch === search) this.projectSearch = null;
  };
  await search.mount(body).catch(() => {});
}
