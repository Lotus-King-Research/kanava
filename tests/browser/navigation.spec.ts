import {test,expect,type Page} from '@playwright/test';
import {chooseProject,showNavigation,menuCommand} from './navigation_helpers';
const headers={'X-Kanava-Client':'navigation-tests'};
async function open(page:Page){const p=await(await page.request.post('/__test/alignment/project',{headers})).json();await page.goto('/');await chooseProject(page,new RegExp(p.project.title));await expect(page.getByRole('textbox',{name:'Translation passage 1',exact:true})).toBeVisible();return p;}

test('two chrome rows replace the sidebar; toolbar actions are icons and pair styling belongs to every pair',async({page})=>{
  await open(page);
  await expect(page.locator('.library,.masthead,.project-heading,.wordmark')).toHaveCount(0);
  await expect(page.locator('.app-bar')).toHaveCount(1);await expect(page.locator('.editor-toolbar')).toHaveCount(1);
  await expect(page.locator('.text-scroll>.reading-toolbar')).toHaveCount(0);
  // Formatting is offered over a selection, filters are in the find bar and the rest is in the command palette (stage 4).
  for(const name of ['Find in text','Undo','Redo','Reader','Research','Notes','Previous unresolved','Next unresolved','Navigate passages']){
    const control=page.getByRole('button',{name,exact:true});await expect(control).toBeVisible();await expect(control.locator('svg')).toHaveCount(1);expect(await control.innerText()).toBe('');
  }
  await expect(page.locator('.editor-toolbar select')).toHaveCount(1);
  await expect(page.locator('.editor-toolbar .style-action')).toHaveCount(0);
  const pair=page.locator('.pair-row[data-segment="2"]');await pair.hover();await expect(pair.getByRole('button',{name:'Passage style',exact:true})).toBeVisible();
  expect(await pair.locator('.pair-tools').evaluate(node=>node.lastElementChild?.getAttribute('aria-haspopup'))).toBe('menu');
  const bounds=await page.locator('.editor-toolbar').evaluate(node=>{const boxes=[...node.querySelectorAll('input,select,button')].map(n=>n.getBoundingClientRect());return{centers:boxes.map(r=>r.top+r.height/2),overflow:node.scrollWidth-node.clientWidth};});
  expect(Math.max(...bounds.centers)-Math.min(...bounds.centers)).toBeLessThan(1);expect(bounds.overflow).toBeLessThan(2);
  await page.screenshot({path:'test-results/navigation-two-level.png'});
});

test('a style choice on an inactive pair never styles the active pair instead',async({page})=>{
  await open(page);const first=page.getByRole('textbox',{name:'Translation passage 1',exact:true});await first.fill('A retained draft on the first pair.');
  const third=page.locator('.pair-row[data-segment="3"]');await third.hover();await third.hover();await third.getByRole('button',{name:'Passage style',exact:true}).click();await page.getByRole('menu',{name:'Passage style',exact:true}).getByRole('menuitemradio',{name:'Heading 2',exact:true}).click();
  await expect(page.locator('.pair-row[data-segment="3"]')).toHaveAttribute('data-format','h2');await expect(page.locator('.pair-row[data-segment="1"]')).toHaveAttribute('data-format','body');await expect(first).toHaveText('A retained draft on the first pair.');
  await page.reload();await expect(page.locator('.pair-row[data-segment="3"]')).toHaveAttribute('data-format','h2');await expect(page.locator('.pair-row[data-segment="3"] .style-tag')).toHaveText('H2');
});

test('hamburger keeps library utilities available with keyboard navigation and reversible motion',async({page})=>{
  await open(page);const trigger=page.getByRole('button',{name:'Application menu',exact:true});await trigger.focus();await trigger.press('Enter');
  const menu=page.getByRole('menu',{name:'Application menu',exact:true});await expect(menu).toBeVisible();
  for(const name of ['Manage library','Backups','Dictionaries','Appearance','Keyboard shortcuts'])await expect(menu.getByRole('menuitem',{name,exact:true})).toBeVisible();
  await expect(menu.getByRole('menuitem',{name:'Manage library',exact:true})).toBeFocused();await page.keyboard.press('End');await expect(menu.getByRole('menuitem',{name:'Keyboard shortcuts',exact:true})).toBeFocused();
  await page.keyboard.press('Escape');await expect(menu).toBeHidden();await expect(trigger).toBeFocused();await expect(trigger).toHaveAttribute('aria-expanded','false');
  await menuCommand(page,'Keyboard shortcuts');await expect(page.getByRole('dialog',{name:'Keyboard shortcuts',exact:true})).toBeVisible();
});

test('Library finds text inside a working translation and reopens it without losing the current draft',async({page})=>{
  const p=await open(page);const keyword='marmalade '+p.project.project_id,content='Unique library keyword '+keyword+'.';const target=page.getByRole('textbox',{name:'Translation passage 1',exact:true});await target.fill(content);await expect(page.locator('.pair-row[data-segment="1"] .save-status')).toHaveAttribute('data-activity','saved');
  await page.getByRole('button',{name:'Library',exact:true}).click();const modal=page.getByRole('dialog',{name:'Library',exact:true});const search=modal.getByRole('searchbox',{name:'Search projects',exact:true});await expect(search).toBeFocused();await search.fill(keyword.toUpperCase());
  await expect(modal.locator('.library-text')).toHaveCount(1);await expect(modal.locator('.library-text')).toContainText(p.project.title);
  await modal.locator('.library-text').click();await expect(modal).toHaveCount(0);await expect(target).toHaveText(content);
  await page.getByRole('button',{name:'Library',exact:true}).click();await search.fill('[definitely absent].*');await expect(modal.locator('.library-text')).toHaveCount(0);await expect(modal.locator('.library-empty')).toContainText('No texts match');
  await page.keyboard.press('Escape');await expect(target).toHaveText(content);
});

test('compact navigator retains passage jumps and reader layouts without a third permanent row',async({page})=>{
  await open(page);await showNavigation(page);await page.getByLabel('Go to passage',{exact:true}).fill('3');await page.getByRole('button',{name:'Go',exact:true}).click();await expect(page.getByRole('dialog',{name:'Passage navigation',exact:true})).toBeHidden();
  await expect(page.locator('.pair-row[data-segment="3"]')).toBeVisible();await page.getByRole('button',{name:'Reader',exact:true}).click();await expect(page.getByRole('button',{name:'Editor',exact:true})).toHaveAttribute('aria-pressed','true');
  await showNavigation(page);await page.getByLabel('Reading layout',{exact:true}).selectOption('target_phonetics_source');await page.keyboard.press('Escape');await expect(page.locator('.reading-unit[data-segment="3"] [data-reader-part]')).toHaveCount(3);
  await page.getByRole('button',{name:'Editor',exact:true}).click();await expect(page.getByRole('button',{name:'Reader',exact:true})).toHaveAttribute('aria-pressed','false');await expect(page.locator('.pair-row .phonetics')).toHaveCount(0);
});

test('formatting icons preserve the exact target selection and never style Tibetan instead',async({page})=>{
  await open(page);const target=page.getByRole('textbox',{name:'Translation passage 1',exact:true});await target.focus();
  await target.evaluate(node=>{getSelection()!.setBaseAndExtent(node.firstChild!,0,node.firstChild!,7);document.dispatchEvent(new Event('selectionchange'));});
  const bold=page.getByRole('button',{name:'Bold',exact:true});await expect(bold).toBeEnabled();await bold.click();await expect(target.locator('b,strong')).toHaveText('Tibetan');await expect(bold).toHaveAttribute('aria-pressed','true');
  await page.getByRole('button',{name:'Undo',exact:true}).click();await expect(target.locator('b,strong')).toHaveCount(0);
  await page.getByRole('button',{name:'Redo',exact:true}).click();await expect(target.locator('b,strong')).toHaveText('Tibetan');
  await page.locator('.pair-row[data-segment="1"] .source-text').evaluate(node=>{getSelection()!.selectAllChildren(node);document.dispatchEvent(new Event('selectionchange'));});
  // The Tibetan is never formatted: the bubble goes away.
  await expect(bold).toBeHidden();
});

test('keyboard reader toggle retains focus and narrow chrome stays one accessible row',async({page})=>{
  await open(page);const reader=page.getByRole('button',{name:'Reader',exact:true});await reader.focus();await reader.press('Space');await expect(page.getByRole('button',{name:'Editor',exact:true})).toBeFocused();
  await page.getByRole('button',{name:'Editor',exact:true}).press('Space');await expect(reader).toBeFocused();
  await page.setViewportSize({width:740,height:1000});await page.getByRole('button',{name:'Navigate passages',exact:true}).focus();await page.getByRole('button',{name:'Navigate passages',exact:true}).press('Enter');
  await expect(page.getByRole('dialog',{name:'Passage navigation',exact:true})).toBeVisible();await page.keyboard.press('Escape');
  const dimensions=await page.evaluate(()=>({page:document.documentElement.scrollWidth,viewport:innerWidth,toolbar:document.querySelector('.editor-toolbar')!.getBoundingClientRect().height}));
  expect(dimensions.page).toBeLessThanOrEqual(dimensions.viewport);expect(dimensions.toolbar).toBeLessThan(80);
  await page.screenshot({path:'test-results/navigation-narrow.png'});
});
