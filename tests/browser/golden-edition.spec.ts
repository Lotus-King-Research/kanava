import {randomUUID} from 'node:crypto';
import {expect, test} from '@playwright/test';

test('Golden Edition pages at the canvas edges, keeps its inspector across pages and keeps decisions and discussion on the selected variant', async ({
  page
}) => {
  const body = 'དང་པོ་ནི། རཏྣ་བྷ་ཝ་བཛྲ། དཱི་པཾ་ཀ་ར། དབྱིངས་ཉིད་རང་གྲོལ། '.repeat(40) + 'ཟབ་མོ་སྙིང་ཐིག་སྦས་པའི་གཏེར་དུ་བཞག །';
  const title = 'ཆོས་ཀྱི་དབྱིངས།\n\n',
    opening = 'རིག་པའི་རང་བཞིན། གནས་ལུགས་འདི་ལས། ';
  const addition = 'དྷརྨ་ཀཱིརྟི་';
  const source = title + opening + body;
  const other =
    title +
    addition.repeat(38) +
    opening.replace('རང་བཞིན', 'ངོ་བོ') +
    body.replace('ཟབ་མོ', 'ཟབ་ཆེན').replace('གཏེར་དུ་བཞག', 'གཏེར་དུ་བཀོད');
  const headers = () => ({'x-kanava-client': 'golden-workbench-test', 'x-operation-id': randomUUID()});
  const start = await page.request.post('/api/golden-editions', {
    headers: headers(),
    data: {
      title: 'Golden Edition browser fixture',
      automatic: [],
      base_witness_id: 'base',
      witnesses: [
        {witness_id: 'base', name: 'Base witness', text: source},
        {witness_id: 'other', name: 'A witness with a long additional passage and a long name', text: other}
      ]
    }
  });
  expect(start.ok()).toBe(true);
  let preparation = await start.json();
  const path = '/api/golden-editions/' + preparation.preparation_id;
  for (const action of ['run', 'run', 'accept', 'run']) {
    const control = await page.request.post(path + '/control', {
      headers: headers(),
      data: {action, expected_version: preparation.entity_version}
    });
    expect(control.ok()).toBe(true);
    if (action === 'run') {
      const step = await page.request.post('/__test/golden-edition/run', {headers: headers()});
      expect(await step.json()).toEqual({processed: true});
    }
    preparation = await (await page.request.get(path)).json();
    expect(preparation.state, preparation.error?.message).not.toBe('blocked');
  }
  expect(preparation.stage).toBe('choose');
  const window = await (await page.request.get(path + '/text')).json();
  const insertSite = window.variants.find((site: {start: number; end: number}) => site.start === site.end);
  const otherSite = window.variants.find((site: {start: number; end: number}) => site.start !== site.end);
  expect(otherSite.discussion.segment_id).toBe(insertSite.discussion.segment_id);
  const later = await (await page.request.get(path + '/text?offset=' + window.next_offset)).json();
  const [recordedLater, laterSite] = later.variants;
  // Pages are fixed: each knows its number and the edition's page count.
  expect([window.page, window.pages, window.previous_offset, later.page, later.previous_offset]).toEqual([
    1,
    2,
    null,
    2,
    window.start
  ]);
  expect(recordedLater.variant_id).toBeGreaterThan(otherSite.variant_id);
  expect(laterSite.variant_id).toBeGreaterThan(recordedLater.variant_id);
  for (const site of [otherSite, recordedLater]) {
    const recorded = await page.request.put(path + '/reading', {
      headers: headers(),
      data: {
        expected_version: preparation.entity_version,
        variant_id: site.variant_id,
        reading: 0,
        reason: ''
      }
    });
    expect(recorded.ok(), await recorded.text()).toBe(true);
    preparation = await recorded.json();
  }
  for (const [site, body] of [
    [insertSite, 'Note at the insertion.'],
    [otherSite, 'Note at the other variant.']
  ]) {
    const note = await page.request.post('/api/projects/' + preparation.project_id + '/threads', {
      headers: headers(),
      data: {
        note_id: randomUUID(),
        operation_id: randomUUID(),
        edition_id: preparation.discussion_edition_id,
        segment_id: site.discussion.segment_id,
        body,
        assigned_to: 'reviewer',
        source_anchor: {start: site.discussion.start, end: site.discussion.end, text: site.discussion.text}
      }
    });
    expect(note.ok()).toBe(true);
  }
  await page.emulateMedia({reducedMotion: 'reduce'});
  await page.setViewportSize({width: 1440, height: 900});
  const translation = await page.request.post('/__test/alignment/project', {headers: headers()});
  expect(translation.ok()).toBe(true);
  const {project: previousProject} = await translation.json();
  await page.goto('/?project=' + previousProject.project_id);
  await expect(page.locator('#app')).toHaveAttribute('data-project', previousProject.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  const appBar = page.getByRole('banner', {name: 'Application bar'});
  const rail = page.locator('.outline-rail');
  await expect(rail).toBeVisible();
  const library = page.getByRole('region', {name: 'Library', exact: true});
  const openFromLibrary = async () => {
    await appBar.locator('.bar-title').click();
    await library.locator(`button[data-project="${preparation.project_id}"]`).click();
  };
  const returnToLibrary = async () => {
    await appBar.locator('.bar-title').click();
    await expect(place).toBeHidden();
    await expect(library.getByRole('searchbox', {name: 'Search projects'})).toBeFocused();
    await expect(page).toHaveURL('/');
  };
  await openFromLibrary();
  const expectGoldenWorkspace = async () => {
    await expect(place.locator('.golden-text')).toBeVisible();
    await expect(appBar.locator('.bar-title-text')).toHaveText('Kanava');
    await expect(appBar.getByRole('combobox', {name: 'Translation edition'})).toHaveCount(0);
    await expect(appBar.getByRole('button', {name: 'Translate', exact: true})).toHaveCount(0);
    await expect(rail).toBeHidden();
    await expect(page).toHaveURL('/?project=' + preparation.project_id);
    // Opened from the Library, it names its own text and no text open before it (W10 is for one started there).
    const header = place.locator('.place-header');
    await expect(header.locator('.place-parent')).toHaveCount(0);
    await expect(header.locator('.pane-title')).toHaveText('Golden Edition');
    await expect(header.locator('.pane-context')).toHaveText('Golden Edition browser fixture');
  };
  await expectGoldenWorkspace();
  await page.goBack();
  await expect(page.locator('#app')).toHaveAttribute('data-project', previousProject.project_id);
  await expect(rail).toBeVisible();
  await openFromLibrary();
  await expectGoldenWorkspace();
  await returnToLibrary();
  await page.goto('/?project=' + preparation.project_id);
  await expectGoldenWorkspace();
  // A direct link to the edition does not start a second, hidden Library.
  await expect(page.locator('.library-home')).toHaveCount(0);
  // Escape with nothing open leaves the edition as Back would, for the Library; Back opens it again.
  await page.keyboard.press('Escape');
  await expect(place).toBeHidden();
  await expect(page).toHaveURL('/');
  await expect(library.locator(`button[data-project="${preparation.project_id}"]`)).toBeVisible();
  await page.goBack();
  await expectGoldenWorkspace();
  const inspector = place.getByRole('complementary', {name: 'Variant inspector'});
  const insertion = place.locator(`.golden-mark[data-variant="${insertSite.variant_id}"]`);
  const otherMark = place.locator(`.golden-mark[data-variant="${otherSite.variant_id}"]`);
  const reader = place.locator('.golden-text');
  const viewBar = place.locator('.fullscreen-header');
  const witnesses = viewBar.getByRole('button', {name: 'Visible witnesses'});
  const legendSwitch = viewBar.getByRole('switch', {name: 'Legend'});
  const legend = place.locator('.golden-legend');
  const alternative = inspector.locator('.golden-reading-choice[data-reading="1"]');
  // The reading's one action, named for what it would do here; ⌘↵ presses it from anywhere in the edition.
  const record = inspector.locator('button[aria-keyshortcuts="Meta+Enter Control+Enter"]');
  const nextVariant = inspector.getByRole('button', {name: 'Next variant', exact: true});
  const previousVariant = inspector.getByRole('button', {name: 'Previous variant', exact: true});
  const readingHeading = inspector.getByRole('heading', {level: 3});
  const selectedMark = place.locator('.golden-mark[aria-current=true]');
  await expect(insertion).toBeVisible();
  // A mark for missing text takes no room: the text either side reads as it prints.
  expect(
    await insertion.evaluate(node => {
      const style = getComputedStyle(node);
      return (
        node.getBoundingClientRect().width +
        parseFloat(style.marginInlineStart) +
        parseFloat(style.marginInlineEnd)
      );
    })
  ).toBeCloseTo(0, 1);
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  expect(await place.evaluate(node => node.getBoundingClientRect().width)).toBe(1440);
  await expect(witnesses).toBeVisible();
  await expect(legend).toBeHidden();
  await legendSwitch.check();
  await expect(legend.getByRole('listitem')).toHaveCount(4);
  expect((await legend.boundingBox())!.y).toBeLessThan((await reader.boundingBox())!.y);
  const folio = place.locator('.golden-folio');
  const heading = (site: {variant_id: number}) =>
    'Variant ' + site.variant_id + ' of ' + preparation.variant_count;
  // The desk opens with its page's first highlight already in the inspector. Project settings are the menu's, not this header's.
  await expect(folio).toHaveText('Page 1 of 2');
  await expect(selectedMark).toHaveAttribute('data-variant', String(window.variants[0].variant_id));
  await expect(readingHeading).toHaveText(heading(window.variants[0]));
  await expect(viewBar.getByRole('button', {name: 'Project settings'})).toHaveCount(0);

  const next = place.getByRole('button', {name: 'Next page'}),
    previous = place.getByRole('button', {name: 'Previous page'});
  const canvas = (await place.locator('.golden-document-body').boundingBox())!;
  const left = (await previous.boundingBox())!,
    right = (await next.boundingBox())!;
  expect(left.x + left.width).toBeLessThanOrEqual(canvas.x);
  expect(right.x).toBeGreaterThanOrEqual(canvas.x + canvas.width);
  expect(right.x + right.width).toBeLessThanOrEqual((await inspector.boundingBox())!.x);
  expect(Math.abs(left.y - right.y)).toBeLessThan(1);
  expect((await reader.boundingBox())!.width).toBeGreaterThan(700);
  const firstText = await reader.innerText();
  await expect(previous).toBeDisabled();
  await inspector.evaluate(node => {
    node.dataset.kept = 'true';
  });
  await page.keyboard.press('ArrowRight');
  await expect(reader).not.toHaveText(firstText);
  await expect(folio).toHaveText('Page 2 of 2');
  // A shad keeps the space before it, so no line opens on a shad; the type's spacing is never stretched.
  await expect(reader).toHaveCSS('text-align', 'start');
  await expect(reader.locator('.golden-nobreak')).toHaveText([' །']);
  await expect(reader.locator('.golden-nobreak')).toHaveCSS('white-space', 'nowrap');
  await expect(selectedMark).toHaveAttribute('data-variant', String(later.variants[0].variant_id));
  await expect(readingHeading).toHaveText(heading(later.variants[0]));
  await expect(previous).toBeEnabled();
  await page.keyboard.press('ArrowLeft');
  await expect(reader).toHaveText(firstText);
  await expect(folio).toHaveText('Page 1 of 2');
  // ↓ and ↑ scroll a page taller than the window, and never turn it.
  await page.setViewportSize({width: 1440, height: 560});
  const documentBody = place.locator('.golden-document-body');
  const scrollTop = () => documentBody.evaluate(node => node.scrollTop);
  expect(await documentBody.evaluate(node => node.scrollHeight > node.clientHeight)).toBe(true);
  await page.keyboard.press('ArrowDown');
  await expect.poll(scrollTop).toBeGreaterThan(0);
  await page.keyboard.press('ArrowUp');
  await expect.poll(scrollTop).toBe(0);
  await expect(folio).toHaveText('Page 1 of 2');
  await expect(reader).toHaveText(firstText);
  await page.setViewportSize({width: 1440, height: 900});
  // A page turn changes the page's text and the inspector's contents; the inspector itself stays.
  await expect(inspector).toHaveAttribute('data-kept', 'true');
  await expect(legend).toBeVisible();
  await legendSwitch.uncheck();
  await expect(legend).toBeHidden();
  await next.focus();
  await page.keyboard.press('Enter');
  await expect(reader).not.toHaveText(firstText);
  await expect(previous).toBeEnabled();
  await previous.click();
  await expect(reader).toHaveText(firstText);
  // The folio opens Go to: a page, or a variant by its number, wherever it is.
  await folio.getByRole('button').click();
  const goTo = page.getByRole('dialog', {name: 'Go to'});
  await expect(goTo.getByLabel('Page', {exact: true})).toBeFocused();
  await goTo.getByLabel('Variant', {exact: true}).fill(String(laterSite.variant_id));
  await page.keyboard.press('Enter');
  await expect(folio).toHaveText('Page 2 of 2');
  await expect(selectedMark).toHaveAttribute('data-variant', String(laterSite.variant_id));
  await expect(goTo).toBeHidden();
  await previous.click();
  await expect(reader).toHaveText(firstText);

  const checkWidth = async () => {
    const overflow = await place.evaluate(node =>
      [
        ...node.querySelectorAll(
          '.fullscreen-header, .golden-legend, .golden-desk, .golden-document-body, .golden-variant-panel, .golden-variant-panel .pane-body, .golden-decision'
        )
      ].map(el => el.scrollWidth - el.clientWidth)
    );
    expect(overflow.every(value => value <= 1)).toBe(true);
  };
  await insertion.click();
  await expect(readingHeading).toHaveText(heading(insertSite));
  await expect(record).toHaveText('Keep this reading');
  const arrowTop = (await nextVariant.boundingBox())!.y;
  await expect(record).toBeInViewport();
  await checkWidth();
  // Readings are cards to choose between: each reading's Tibetan, then the witnesses that have it, and no status words.
  await expect(inspector.getByRole('radio')).toHaveCount(2);
  await expect(inspector.getByRole('radio', {checked: true})).toHaveAttribute('data-reading', '0');
  await expect(inspector.getByText('In edition')).toHaveCount(0);
  // A reading card sets its Tibetan exactly as the text is set.
  const type = (node: Element) =>
    ['fontFamily', 'fontSize', 'fontWeight', 'letterSpacing', 'lineHeight', 'textAlign'].map(
      key => getComputedStyle(node)[key as 'fontFamily']
    );
  expect(await inspector.locator('.golden-reading-text.tibetan').first().evaluate(type)).toEqual(
    await reader.evaluate(type)
  );
  const otherCard = inspector.locator('.golden-reading[data-reading="1"]');
  await expect(otherCard.locator('.golden-source-name')).toHaveText([
    'A witness with a long additional passage and a long name'
  ]);
  // Where a witness has the reading unfolds only once the pointer has rested on the card for a moment.
  const details = otherCard.locator('.golden-source-more');
  await expect(details).toBeHidden();
  await otherCard.hover();
  // Past half the one-second rest, with room for the check itself before the reveal.
  await page.waitForTimeout(650);
  await expect(details).toBeHidden();
  await expect(details).toBeVisible();
  await alternative.click();
  await expect(reader).toContainText(addition);
  // Arrow keys move the choice between the cards, previewing each reading, and leave the page where it is.
  await expect(alternative).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(reader).not.toContainText(addition);
  await expect(inspector.getByRole('radio', {checked: true})).toHaveAttribute('data-reading', '0');
  await page.keyboard.press('ArrowDown');
  await expect(reader).toContainText(addition);
  await expect(folio).toHaveText('Page 1 of 2');
  expect((await (await page.request.get(path)).json()).decision_count).toBe(2);
  await nextVariant.click();
  await expect(reader).not.toContainText(addition);
  await expect(readingHeading).toHaveText(heading(otherSite));
  expect((await nextVariant.boundingBox())!.y).toBe(arrowTop);
  await expect(selectedMark).toHaveAttribute('data-variant', String(otherSite.variant_id));
  await nextVariant.click();
  await expect(selectedMark).toHaveAttribute('data-variant', String(recordedLater.variant_id));
  await expect(inspector.getByText('Recorded by you', {exact: true})).toBeVisible();
  // Recorded as it stands, the reading's action rests.
  await expect(record).toHaveText('Recorded');
  await expect(record).toBeDisabled();
  await nextVariant.click();
  await expect(selectedMark).toHaveAttribute('data-variant', String(laterSite.variant_id));
  await expect(selectedMark).toBeInViewport();
  expect((await nextVariant.boundingBox())!.y).toBe(arrowTop);
  await expect(nextVariant).toBeDisabled();
  await previousVariant.click();
  await expect(selectedMark).toHaveAttribute('data-variant', String(recordedLater.variant_id));
  await previousVariant.click();
  await expect(selectedMark).toHaveAttribute('data-variant', String(otherSite.variant_id));
  const discussion = inspector.getByRole('tab', {name: 'Discussion'});
  await inspector.getByRole('tab', {name: 'Readings'}).focus();
  await page.keyboard.press('ArrowRight');
  await expect(discussion).toHaveAttribute('aria-selected', 'true');
  await expect(inspector.getByText('Note at the other variant.')).toBeVisible();
  await expect(inspector.getByText('Note at the insertion.')).toHaveCount(0);
  const composer = inspector.getByLabel('New note', {exact: true});
  const comment = 'Compare this reading with the facsimile.';
  await composer.fill(comment);
  await page.keyboard.press('ArrowLeft');
  await expect(composer).toHaveJSProperty('selectionStart', comment.length - 1);
  const posted = page.waitForResponse(
    response =>
      response.ok() &&
      response.request().method() === 'POST' &&
      response.url().endsWith(`/api/projects/${preparation.project_id}/threads`)
  );
  await inspector.getByRole('button', {name: 'Add note', exact: true}).click();
  const {annotation_id: threadId} = await (await posted).json();
  const thread = inspector.locator(`[data-thread="note:${threadId}"]`);
  await expect(thread.getByText('Compare this reading with the facsimile.')).toBeVisible();
  await thread.getByLabel('Reply to this note').fill('The facsimile agrees here.');
  await thread.getByRole('button', {name: 'Reply', exact: true}).click();
  await expect(thread.getByText('The facsimile agrees here.')).toBeVisible();
  await thread.getByRole('button', {name: 'Resolve', exact: true}).click();
  await expect(thread).toHaveAttribute('data-status', 'completed');
  await previousVariant.click();
  await expect(inspector.getByText('Note at the insertion.')).toBeVisible();
  await expect(inspector.getByText('Note at the other variant.')).toHaveCount(0);
  await expect(thread).toHaveCount(0);
  // The reading chosen at the insertion and never recorded comes back with it, until it is discarded.
  await expect(reader).toContainText(addition);
  await inspector.getByRole('tab', {name: 'Readings'}).click();
  await expect(inspector.getByText('Not recorded yet', {exact: true})).toBeVisible();
  await inspector.getByRole('button', {name: 'Discard change'}).click();
  await expect(reader).not.toContainText(addition);
  await witnesses.click();
  const filters = page.getByRole('dialog', {name: 'Visible witnesses'});
  const otherWitness = filters.getByRole('checkbox', {name: /long additional passage/});
  await otherWitness.uncheck();
  await expect(insertion).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(place).toBeVisible();
  // The filter says that it hides a witness, and stays with the edition's place.
  await expect(witnesses).toHaveText('Visible witnesses · 1 of 2');
  await page.reload();
  await expect(readingHeading).toHaveText(heading(insertSite));
  await expect(witnesses).toHaveText('Visible witnesses · 1 of 2');
  await expect(insertion).toHaveCount(0);
  await witnesses.click();
  await otherWitness.check();
  await page.keyboard.press('Escape');
  await expect(insertion).toBeVisible();
  await expect(witnesses).toHaveText('Visible witnesses');

  await page.setViewportSize({width: 390, height: 850});
  await page.reload();
  await expect(insertion).toBeVisible();
  await expect(inspector).toBeHidden();
  await expect(witnesses).toBeInViewport();
  await legendSwitch.check();
  await expect(legend).toBeInViewport();
  await checkWidth();
  await legendSwitch.uncheck();
  await otherMark.click();
  await discussion.click();
  await expect(thread).toHaveAttribute('data-status', 'completed');
  await thread.locator('.conv-thread-line').click();
  await expect(thread.getByText('The facsimile agrees here.')).toBeVisible();
  await thread.getByRole('button', {name: 'Reopen', exact: true}).click();
  await expect(thread).toHaveAttribute('data-status', 'open');
  await inspector.getByRole('tab', {name: 'Readings'}).click();
  await page.keyboard.press('Escape');
  await expect(inspector).toBeHidden();
  await insertion.click();
  await expect(record).toBeInViewport();
  await checkWidth();
  await page.keyboard.press('Escape');
  await expect(inspector).toBeHidden();
  await expect(place).toBeVisible();

  await insertion.click();
  await alternative.click();
  await expect(reader).toContainText(addition);
  await expect(inspector.getByLabel('Editorial reason')).toHaveValue('');
  await reader.evaluate(node => {
    node.dataset.renders = '0';
    new MutationObserver(() => {
      node.dataset.renders = String(Number(node.dataset.renders) + 1);
    }).observe(node, {childList: true});
  });
  const saved = page.waitForResponse(response => response.url().endsWith(path + '/reading') && response.ok());
  let release!: () => void;
  const delayed = new Promise<void>(resolve => (release = resolve));
  const advance = (url: URL) => url.pathname === path + '/text' && url.searchParams.has('advance');
  let failNext = false;
  await page.route(advance, async route => {
    if (failNext) {
      failNext = false;
      return route.fulfill({status: 503, json: {code: 'UNAVAILABLE', message: 'Next variant unavailable.'}});
    }
    await delayed;
    await route.continue();
  });
  await expect(record).toHaveText('Use this reading');
  await record.click();
  const savedReading = await (await saved).json();
  expect(savedReading.decision_count).toBe(3);
  await expect(record).toHaveText('Recorded');
  await expect(record).toBeDisabled();
  await expect(inspector.getByText('Not recorded yet', {exact: true})).toBeHidden();
  expect(await page.evaluate(() => performance.getEntriesByName('kanava.reading.save').length)).toBe(1);
  release();
  // Advance skips a recorded variant on this page and another on the destination page.
  await expect(folio).toHaveText('Page 3 of 3');
  await expect(selectedMark).toHaveAttribute('data-variant', String(laterSite.variant_id));
  await expect(readingHeading).toHaveText(heading(laterSite));
  await expect(reader).toHaveAttribute('data-renders', '1');

  // Two earlier readings still need decisions, and the witness filter hides the first.
  let version = savedReading.entity_version;
  for (const site of [insertSite, otherSite]) {
    const cleared = await page.request.post(path + '/reading/clear', {
      headers: headers(),
      data: {
        expected_version: version,
        variant_id: site.variant_id
      }
    });
    expect(cleared.ok(), await cleared.text()).toBe(true);
    version = (await cleared.json()).entity_version;
  }
  // A reload comes back to the variant the editor was on, on its page as the edition is now paged.
  await page.reload();
  await expect(folio).toHaveText('Page 2 of 2');
  await expect(selectedMark).toHaveAttribute('data-variant', String(laterSite.variant_id));
  await witnesses.click();
  await otherWitness.uncheck();
  await page.keyboard.press('Escape');
  await place.locator(`.golden-mark[data-variant="${laterSite.variant_id}"]`).click();
  await expect(nextVariant).toBeDisabled();
  const finished = inspector.getByText('All readings in this view are recorded.', {exact: true});
  failNext = true;
  await expect(record).toHaveText('Keep this reading');
  await record.click();
  await expect(page.getByText('Next variant unavailable.')).toBeVisible();
  await expect(readingHeading).toHaveText(heading(laterSite));
  await expect(inspector.getByText(/^Recorded by /)).toBeVisible();
  await expect(finished).toBeHidden();
  await expect(record).toHaveText('Recorded');

  // The next variant that needs review is a step of its own, past the variants the filter hides.
  await place.getByRole('button', {name: 'Next to review'}).click();
  await expect(folio).toHaveText('Page 1 of 2');
  await expect(selectedMark).toHaveAttribute('data-variant', String(otherSite.variant_id));
  await expect(readingHeading).toHaveText(heading(otherSite));

  await expect(record).toHaveText('Keep this reading');
  await record.click();
  await expect(finished).toBeVisible();
  await expect(readingHeading).toHaveText(heading(otherSite));
  await witnesses.click();
  await otherWitness.check();
  await page.keyboard.press('Escape');
  await expect(finished).toBeHidden();
  await page.keyboard.press(']');
  await expect(selectedMark).toHaveAttribute('data-variant', String(insertSite.variant_id));
  await expect(readingHeading).toHaveText(heading(insertSite));
  await alternative.click();
  await expect(record).toHaveText('Use this reading');
  await record.click();
  await expect(inspector.getByText(/^Recorded by /)).toBeVisible();
  await expect(finished).toBeVisible();
  await expect(readingHeading).toHaveText(heading(insertSite));
  // A slow acknowledgement must leave the next edit in place and prevent a duplicate write.
  const reasonInput = inspector.getByLabel('Editorial reason');
  await reasonInput.fill('First reason');
  const pending = new Promise<void>(resolve => (release = resolve));
  await page.route(
    path + '/reading',
    async route => {
      await pending;
      await route.continue();
    },
    {times: 1}
  );
  await record.click();
  await expect(record).toHaveText('Recording…');
  await reasonInput.fill('Newer reason');
  await expect(record).toBeDisabled();
  release();
  await expect(record).toBeEnabled();
  await expect(record).toHaveText('Update reason');
  await expect(reasonInput).toHaveValue('Newer reason');
  await page.reload();
  await expect(reader).toContainText(addition);
  await returnToLibrary();
});

test('Golden Edition takes a reading of one’s own where the witnesses agree and at a variant', async ({
  page
}) => {
  const title = 'ཆོས་ཀྱི་དབྱིངས།\n\n';
  const agreed = 'གནས་ལུགས་འདི་ལས། སྣང་བ་མཐའ་དག་རང་གྲོལ། ';
  const headers = () => ({'x-kanava-client': 'golden-workbench-test', 'x-operation-id': randomUUID()});
  const start = await page.request.post('/api/golden-editions', {
    headers: headers(),
    data: {
      title: 'Readings of one’s own',
      automatic: [],
      base_witness_id: 'base',
      witnesses: [
        {witness_id: 'base', name: 'Base witness', text: title + 'རིག་པའི་རང་བཞིན། ' + agreed},
        {witness_id: 'other', name: 'Other witness', text: title + 'རིག་པའི་ངོ་བོ། ' + agreed}
      ]
    }
  });
  expect(start.ok()).toBe(true);
  let preparation = await start.json();
  const path = '/api/golden-editions/' + preparation.preparation_id;
  for (const action of ['run', 'run', 'accept', 'run']) {
    const control = await page.request.post(path + '/control', {
      headers: headers(),
      data: {action, expected_version: preparation.entity_version}
    });
    expect(control.ok()).toBe(true);
    if (action === 'run') {
      const step = await page.request.post('/__test/golden-edition/run', {headers: headers()});
      expect(await step.json()).toEqual({processed: true});
    }
    preparation = await (await page.request.get(path)).json();
    expect(preparation.state, preparation.error?.message).not.toBe('blocked');
  }
  expect(preparation.stage).toBe('choose');
  const variants: number = preparation.variant_count;
  const added = variants + 1;
  await page.emulateMedia({reducedMotion: 'reduce'});
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto('/?project=' + preparation.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  const reader = place.locator('.golden-text');
  const inspector = place.getByRole('complementary', {name: 'Variant inspector'});
  const heading = inspector.getByRole('heading', {level: 3});
  const own = inspector.getByLabel('Your reading', {exact: true});
  const hint = inspector.locator('.golden-add-hint');
  const addReading = inspector.getByRole('button', {name: 'Add reading', exact: true});
  const bubble = page.getByRole('toolbar', {name: 'Selection'});
  const notice = page.locator('#notifications .notice');
  await expect(heading).toHaveText('Variant 1 of ' + variants);
  // Drags from the first of the words to the last, as an editor selects them.
  const select = async (from: string, to: string) => {
    const [x1, y1, x2, y2] = await reader.evaluate(
      (root, [from, to]) => {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        const nodes: [Node, number][] = [];
        let all = '';
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          nodes.push([node, all.length]);
          all += node.textContent;
        }
        const at = (offset: number): [Node, number] => {
          let index = nodes.length - 1;
          while (nodes[index][1] > offset) index--;
          return [nodes[index][0], offset - nodes[index][1]];
        };
        const first = all.indexOf(from);
        const range = document.createRange();
        range.setStart(...at(first));
        range.setEnd(...at(all.indexOf(to, first) + to.length));
        const rects = [...range.getClientRects()].filter(rect => rect.width > 0);
        const [head, tail] = [rects[0], rects[rects.length - 1]];
        return [head.left + 2, head.top + head.height / 2, tail.right - 2, tail.top + tail.height / 2];
      },
      [from, to]
    );
    await page.mouse.move(x1, y1);
    await page.mouse.down();
    await page.mouse.move(x2, y2, {steps: 8});
    await page.mouse.up();
  };

  // Words that reach into a variant make no reading of their own: the editor is told where the variant is.
  await select('བཞིན', 'གནས');
  await bubble.getByRole('button', {name: 'Add a reading', exact: true}).click();
  await expect(notice.filter({hasText: 'The selection reaches into variant 1.'})).toBeVisible();
  await expect(own).toHaveCount(0);
  // The refused selection stays for the editor to change; a drag that starts inside it would move its text.
  await page.evaluate(() => getSelection()?.removeAllRanges());

  // Where the witnesses agree, the selection becomes whole syllables, and those words are its first reading.
  await select('གནས', 'ལུགས');
  await expect(bubble).toBeVisible();
  await bubble.getByRole('button', {name: 'Add a reading', exact: true}).click();
  await expect(bubble).toBeHidden();
  await expect(heading).toHaveText('Add a reading');
  await expect(inspector.getByText('Where the witnesses agree', {exact: true})).toBeVisible();
  await expect(own).toBeFocused();
  await expect(own).toHaveValue('གནས་ལུགས་');
  await expect(addReading).toBeDisabled();
  await expect(hint).toHaveText('Change the words to make a reading of your own.');
  // Without the tsheg that ends the words, the reading would run into the words after it.
  await own.fill('གནས་ཚུལ');
  await expect(addReading).toBeEnabled();
  await expect(hint).toContainText('runs into the words after it');
  await own.fill('གནས་ཚུལ་');
  await expect(hint).toBeHidden();
  await page.keyboard.press('ControlOrMeta+Enter');
  // The words became an emendation after the variants, with the new reading picked and previewed, not yet recorded;
  // the collation's variants keep their numbers.
  await expect(heading).toHaveText('Emendation E1');
  await expect(inspector.getByRole('radio', {checked: true})).toHaveAttribute('data-reading', '1');
  await expect(inspector.locator('.golden-reading[data-reading="1"]')).toContainText('Added by you');
  await expect(reader).toContainText('གནས་ཚུལ་འདི་ལས');
  await expect(inspector.getByText('Not recorded yet', {exact: true})).toBeVisible();
  await inspector.locator('button[aria-keyshortcuts="Meta+Enter Control+Enter"]').click();
  await expect
    .poll(async () => {
      const text = await (await page.request.get(path + '/text')).json();
      const site = text.variants.find((item: {variant_id: number}) => item.variant_id === added);
      return [
        text.variants.length,
        site.decision?.reading,
        site.readings[1].text,
        site.readings[1].added?.actor
      ];
    })
    .toEqual([added, 1, 'གནས་ཚུལ་', 'local-user']);

  // At a variant: the inspector opens the form, Escape puts it away, and A opens it again.
  const mark = place.locator('.golden-mark[data-variant="1"]');
  await mark.click();
  await expect(heading).toHaveText(`Variant 1 of ${variants}`);
  await inspector.getByRole('button', {name: 'Add a reading', exact: true}).click();
  await expect(heading).toHaveText('Add a reading');
  await expect(inspector.getByText(`Variant 1 of ${variants}`, {exact: true})).toBeVisible();
  await expect(own).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(own).toHaveCount(0);
  await expect(heading).toHaveText(`Variant 1 of ${variants}`);
  await expect(mark).toBeFocused();
  await page.keyboard.press('a');
  await expect(own).toBeFocused();
  await own.fill('ཞི་བ');
  await addReading.click();
  await expect(heading).toHaveText(`Variant 1 of ${variants}`);
  await expect(inspector.getByRole('radio')).toHaveCount(3);
  await expect(inspector.getByRole('radio', {checked: true})).toHaveAttribute('data-reading', '2');
  await expect(inspector.locator('.golden-reading[data-reading="2"]')).toContainText('Added by you');
  await expect(reader).toContainText('ཞི་བ');
});

test('Golden Edition edits the text from the caret, records it as an emendation, and lets its maker change or remove it', async ({
  page
}) => {
  const title = 'ཆོས་ཀྱི་དབྱིངས།\n\n';
  const agreed = 'གནས་ལུགས་འདི་ལས། སྣང་བ་མཐའ་དག་རང་གྲོལ། ';
  const headers = () => ({'x-kanava-client': 'golden-workbench-test', 'x-operation-id': randomUUID()});
  const start = await page.request.post('/api/golden-editions', {
    headers: headers(),
    data: {
      title: 'Edits of the text',
      automatic: [],
      base_witness_id: 'base',
      witnesses: [
        {witness_id: 'base', name: 'Base witness', text: title + 'རིག་པའི་རང་བཞིན། ' + agreed},
        {witness_id: 'other', name: 'Other witness', text: title + 'རིག་པའི་ངོ་བོ། ' + agreed}
      ]
    }
  });
  expect(start.ok()).toBe(true);
  let preparation = await start.json();
  const path = '/api/golden-editions/' + preparation.preparation_id;
  for (const action of ['run', 'run', 'accept', 'run']) {
    const control = await page.request.post(path + '/control', {
      headers: headers(),
      data: {action, expected_version: preparation.entity_version}
    });
    expect(control.ok()).toBe(true);
    if (action === 'run') {
      const step = await page.request.post('/__test/golden-edition/run', {headers: headers()});
      expect(await step.json()).toEqual({processed: true});
    }
    preparation = await (await page.request.get(path)).json();
    expect(preparation.state, preparation.error?.message).not.toBe('blocked');
  }
  const variants: number = preparation.variant_count;
  await page.emulateMedia({reducedMotion: 'reduce'});
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto('/?project=' + preparation.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  const reader = place.locator('.golden-text');
  const inspector = place.getByRole('complementary', {name: 'Variant inspector'});
  const heading = inspector.getByRole('heading', {level: 3});
  const bubble = page.getByRole('toolbar', {name: 'Selection'});
  const editor = inspector.getByLabel('The text here', {exact: true});
  const record = inspector.getByRole('button', {name: 'Record edit', exact: true});
  await expect(heading).toHaveText('Variant 1 of ' + variants);
  // Clicks just before a character of these words, as an editor puts the caret there.
  const clickBefore = async (words: string, at = 0) => {
    const [x, y] = await reader.evaluate(
      (root, [words, at]) => {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          const index = node.textContent!.indexOf(words as string);
          if (index < 0) continue;
          const range = document.createRange();
          range.setStart(node, index + (at as number));
          range.setEnd(node, index + (at as number) + 1);
          const rect = range.getClientRects()[0];
          return [rect.left + 1, rect.top + rect.height / 2];
        }
        throw new Error('No such words');
      },
      [words, at] as [string, number]
    );
    await page.mouse.click(x, y);
  };

  // A click in words the witnesses agree on puts the caret there, and the bubble offers to edit the text from it.
  await clickBefore('མཐའ་དག');
  await expect(bubble).toBeVisible();
  await expect(bubble.getByRole('button', {name: 'Add a reading', exact: true})).toBeHidden();
  await bubble.getByRole('button', {name: 'Edit', exact: true}).click();
  await expect(heading).toHaveText('Edit the text');
  await expect(inspector.getByText('Where the witnesses agree', {exact: true})).toBeVisible();
  // The editor holds the clause, with the caret where the click put it.
  await expect(editor).toBeFocused();
  await expect(editor).toHaveValue('སྣང་བ་མཐའ་དག་རང་གྲོལ། ');
  expect(await editor.evaluate((field: HTMLTextAreaElement) => field.selectionStart)).toBe('སྣང་བ་'.length);
  await expect(record).toBeDisabled();
  // The text shows the edit as it is written.
  await page.keyboard.press('Shift+End');
  await page.keyboard.type('ཐམས་ཅད་རང་གྲོལ། ');
  await expect(editor).toHaveValue('སྣང་བ་ཐམས་ཅད་རང་གྲོལ། ');
  await expect(reader).toContainText('སྣང་བ་ཐམས་ཅད་རང་གྲོལ');
  await expect(record).toBeEnabled();
  await inspector.getByLabel('Editorial reason', {exact: true}).fill('Reads better');
  await page.keyboard.press('ControlOrMeta+Enter');
  // Recorded in one step, as an emendation of its own number; the collation's variants keep theirs.
  await expect(heading).toHaveText('Emendation E1');
  const recordedNotice = page
    .locator('#notifications .notice')
    .filter({hasText: 'Recorded as emendation E1.'});
  await expect(recordedNotice).toBeVisible();
  expect(await recordedNotice.evaluate(el => el.getBoundingClientRect().right)).toBeLessThanOrEqual(
    await inspector.evaluate(el => el.getBoundingClientRect().left)
  );
  await expect
    .poll(async () => {
      const site = (await (await page.request.get(path + '/variant?label=E1')).json()).variant;
      return [
        site.decision?.reading,
        site.decision?.reason,
        site.readings.map((r: {text: string}) => r.text)
      ];
    })
    .toEqual([1, 'Reads better', ['མཐའ་དག་', 'ཐམས་ཅད་']]);
  await expect(reader).toContainText('སྣང་བ་ཐམས་ཅད་རང་གྲོལ');

  // Go to finds it by its number.
  const folio = place.locator('.golden-folio-button');
  await folio.click();
  const goTo = page.locator('.golden-goto');
  await goTo.getByLabel('Variant', {exact: true}).fill('1');
  await page.keyboard.press('Enter');
  await expect(heading).toHaveText('Variant 1 of ' + variants);
  await folio.click();
  await goTo.getByLabel('Variant', {exact: true}).fill('e1');
  await page.keyboard.press('Enter');
  await expect(heading).toHaveText('Emendation E1');

  // Edited again where the text has it, the emendation is changed, not the words beside it: from a caret at its edge,
  // with the caret where it was, or with E once a click opens it. Nothing is added beside it.
  const yours = inspector.getByLabel('Your reading', {exact: true});
  await clickBefore('རང་གྲོལ');
  await expect(bubble).toBeVisible();
  await bubble.getByRole('button', {name: 'Edit', exact: true}).click();
  await expect(heading).toHaveText('Change your reading');
  await expect(yours).toBeFocused();
  await expect(yours).toHaveValue('ཐམས་ཅད་');
  expect(await yours.evaluate((field: HTMLTextAreaElement) => field.selectionStart)).toBe('ཐམས་ཅད་'.length);
  await page.keyboard.press('Escape');
  await expect(yours).toHaveCount(0);
  // A click in it opens it, leaving no caret behind to edit the page's first words from.
  await clickBefore('ཅད་');
  await expect(heading).toHaveText('Emendation E1');
  await expect(bubble).toBeHidden();
  await page.keyboard.press('e');
  await expect(heading).toHaveText('Change your reading');
  // Its words back to the witnesses' are not a change: removing it is.
  await yours.fill('མཐའ་དག་');
  await expect(
    inspector.getByText('These are the witnesses’ words: remove your reading to have them again.')
  ).toBeVisible();
  await expect(inspector.getByRole('button', {name: 'Save change', exact: true})).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(heading).toHaveText('Emendation E1');
  const readings = (await (await page.request.get(path + '/variant?label=E1')).json()).variant.readings;
  expect(readings.map((r: {text: string}) => r.text)).toEqual(['མཐའ་དག་', 'ཐམས་ཅད་']);

  // Its maker changes the words; the edit stays recorded with them.
  const own = inspector.locator('.golden-reading[data-reading="1"]');
  await own.getByRole('button', {name: 'Change', exact: true}).click();
  await expect(heading).toHaveText('Change your reading');
  await inspector.getByLabel('Your reading', {exact: true}).fill('ཀུན་');
  await inspector.getByRole('button', {name: 'Save change', exact: true}).click();
  await expect(heading).toHaveText('Emendation E1');
  await expect(reader).toContainText('སྣང་བ་ཀུན་རང་གྲོལ');

  // Removed, the emendation is gone and the text has the witnesses' words again.
  await own.getByRole('button', {name: 'Remove', exact: true}).click();
  const confirm = page.getByRole('dialog', {name: 'Remove your reading?'});
  await expect(confirm).toContainText('Emendation E1 is removed');
  await confirm.getByRole('button', {name: 'Remove reading', exact: true}).click();
  await expect(reader).toContainText('སྣང་བ་མཐའ་དག་རང་གྲོལ');
  await expect.poll(async () => (await (await page.request.get(path)).json()).emendation_count).toBe(0);

  // E edits from the caret too; Escape puts the editor away and leaves the text as it was.
  await clickBefore('རང་གྲོལ');
  await page.keyboard.press('e');
  await expect(heading).toHaveText('Edit the text');
  await page.keyboard.press('Delete');
  await expect(reader).toContainText('སྣང་བ་མཐའ་དག་ང་གྲོལ');
  await page.keyboard.press('Escape');
  await expect(editor).toHaveCount(0);
  await expect(reader).toContainText('སྣང་བ་མཐའ་དག་རང་གྲོལ');
});
