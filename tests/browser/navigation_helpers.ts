import {expect,type Page} from '@playwright/test';

/** The text is on screen: the editor or the Reader has mounted its passages, or source editing is open. */
export async function textReady(page:Page,timeout=15000) {
  await expect.poll(async()=>await page.locator('.source-edit-workspace').isVisible()||await page.locator('.text-scroll[data-mounted="true"]').count()>0,{timeout}).toBe(true);
}
export async function chooseProject(page:Page,name:string|RegExp,timeout=5000) {
  const search=page.getByRole('searchbox',{name:'Search projects',exact:true});
  // The bar's title opens the Library; on the Library screen its search is already there. Whichever shows first decides.
  const title=page.locator('.bar-title'),list=page.getByRole('group',{name:'Library layout',exact:true}).getByRole('button',{name:'List',exact:true});
  await expect(search.or(title).or(list).first()).toBeVisible();
  if(!await search.isVisible()&&!await list.isVisible())await title.click();
  // The Library opens in the layout used last; projects are chosen from its list.
  await expect(search.or(list).first()).toBeVisible();if(!await search.isVisible())await list.click();
  await expect(search).toBeVisible();
  const query=typeof name==='string'?name:name.source.replace(/\\(.)/g,'$1').replace(/^\^|\$$/g,'');
  await search.fill(query);
  const choice=page.locator('.library-texts').getByRole('button',{name,exact:typeof name==='string'});
  await expect(choice).toBeVisible();await expect(page.locator('.library-browser[aria-busy="true"]')).toHaveCount(0);
  const id=await choice.getAttribute('data-project');await choice.click();
  await expect(page.locator('#app')).toHaveAttribute('data-project',id!);
  await expect(page.locator('.fullscreen-view[data-view=library]')).toHaveCount(0,{timeout});
  await textReady(page);
}
/** Goes to a passage as a translator does, with ⌘P and its number; source editing keeps its own go-to field. */
export async function goToPassage(page:Page,id:number) {
  // After a reload the text must be there before ⌘P can offer its passages.
  await textReady(page);
  if(await page.locator('.source-edit-workspace').isVisible()){await page.getByLabel('Go to passage',{exact:true}).fill(String(id));await page.getByRole('button',{name:'Go',exact:true}).click();return;}
  await page.keyboard.press('ControlOrMeta+p');
  const field=page.getByRole('combobox',{name:'Search',exact:true});await expect(field).toBeFocused();
  await field.fill(String(id));await expect(page.getByRole('option',{name:new RegExp(`^Passage ${id}\\b`)})).toBeVisible();
  await field.press('Enter');await expect(field).toHaveCount(0);
  await expect(page.locator(`.text-scroll [data-segment="${id}"]`).first()).toBeVisible();
}
/** The outline rail, open: a column where there is room, otherwise the strip opened over the text. */
export async function showRail(page:Page) {
  const rail=page.getByRole('complementary',{name:'Outline',exact:true});await expect(rail).toBeVisible();
  const toggle=rail.getByRole('button',{name:'Contents',exact:true});
  if(await toggle.isVisible()&&await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
  await expect(rail.locator('.rail-legend')).toBeVisible();
  return rail;
}
export async function menuCommand(page:Page,name:string) {
  const toggle=page.getByRole('button',{name:'Application menu',exact:true});
  if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
  await page.getByRole('menuitem',{name,exact:true}).click();await expect(page.getByRole('menu',{name:'Application menu',exact:true})).toBeHidden();
}
/** Settings, open at one of its sections; returns the Settings place. */
export async function openSettings(page:Page,section:string) {
  await menuCommand(page,'Settings');const settings=page.getByRole('region',{name:'Settings',exact:true});await expect(settings).toBeVisible();
  await settings.getByRole('navigation',{name:'Settings sections',exact:true}).getByRole('button',{name:section,exact:true}).click();
  await expect(settings.getByRole('region',{name:section,exact:true})).toBeVisible();
  return settings;
}

/** Existing metadata/recovery regressions deliberately use the secondary editor. */
export async function legacyGlossary(page:Page,timeout=5000) {
  const advanced=page.getByRole('button',{name:'Advanced',exact:true});await expect(advanced).toBeVisible();if(await advanced.getAttribute('aria-expanded')!=='true')await advanced.click();
  const compatibility=page.locator('.glossary-compatibility');if(await compatibility.getAttribute('open')===null)await compatibility.locator(':scope > summary').click();
  const details=page.locator('.legacy-entry-editor');await expect(details).toBeVisible({timeout});
  if(await details.getAttribute('open')===null)await details.locator(':scope > summary').click();
}

/** Older apparatus/recovery regressions use the retained advanced notes tools. */
export async function legacyNotes(page:Page){
  const toggle=page.getByRole('button',{name:'References & advanced',exact:true});await expect(toggle).toBeVisible();
  if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
  await expect(page.locator('.editorial-workbench')).toBeVisible();
}
