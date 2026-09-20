import {expect,type Page} from '@playwright/test';

export async function chooseProject(page:Page,name:string|RegExp,timeout=5000) {
  const search=page.getByRole('searchbox',{name:'Search projects',exact:true});
  if(!await search.isVisible())await page.getByRole('button',{name:'Library',exact:true}).click();
  await expect(search).toBeVisible();
  const query=typeof name==='string'?name:name.source.replace(/\\(.)/g,'$1').replace(/^\^|\$$/g,'');
  await search.fill(query);
  const choice=page.locator('.library-browser').getByRole('button',{name,exact:typeof name==='string'});
  await expect(choice).toBeVisible();await expect(page.locator('.library-browser[aria-busy="true"]')).toHaveCount(0);
  const id=await choice.getAttribute('data-project');await choice.click();
  await expect(page.locator('#app')).toHaveAttribute('data-project',id!);
  await expect(page.locator('.library-dialog')).toHaveCount(0,{timeout});
  await expect.poll(async()=>await page.locator('.source-edit-workspace').isVisible()||await page.getByRole('button',{name:'Navigate passages',exact:true}).isEnabled()).toBe(true);
}
export async function showNavigation(page:Page) {
  const toggle=page.getByRole('button',{name:'Navigate passages',exact:true});
  if(await page.locator('.source-edit-workspace').isVisible())return;
  await expect(toggle).toBeVisible();await expect(toggle).toBeEnabled();
  if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
  await expect(page.getByRole('dialog',{name:'Passage navigation',exact:true})).toBeVisible();
}
export async function menuCommand(page:Page,name:string) {
  const toggle=page.getByRole('button',{name:'Application menu',exact:true});
  if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
  await page.getByRole('menuitem',{name,exact:true}).click();await expect(page.getByRole('menu',{name:'Application menu',exact:true})).toBeHidden();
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
