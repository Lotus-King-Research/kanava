import {expect, test} from '@playwright/test';
import {openText, row, type Fixture} from './recovery_helpers';

// The end of a hosted sign-in (#401). The test server is local Kanava, so the page names an account as a hosted page does,
// recovery is kept per account, and the library answers 401 as the hosted server does once a session has ended. Signing in
// is the hosted sign-in page's form, which the server answers by sending the browser to /.
const headers = {'X-Kanava-Client': 'session-end'};
const login =
  '<!doctype html><title>Sign in · Kanava</title><form action="/auth/login" method="post"><button type="submit">Sign in</button></form>';

test('an ended sign-in asks to sign in again and returns to the same place with unsaved work offered back', async ({
  page
}) => {
  const p: Fixture = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.route(
    url => url.pathname === '/',
    async route => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        body: (await response.text()).replace(
          '<head>',
          '<head><meta name="kanava-account" content="session-end-test">'
        )
      });
    }
  );
  await page.route('**/api/account/recovery', route =>
    route.fulfill({json: route.request().method() === 'GET' ? {entries: []} : {saved: true}})
  );
  await openText(page, p);
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const typed = 'Written after the sign-in ended.';

  // The session ends: every request is refused from now on, and the first refusal says so.
  await page.route('**/api/**', route =>
    route.fulfill({status: 401, json: {code: 'AUTHENTICATION_REQUIRED', message: 'Sign in to Kanava.'}})
  );
  await row(page).getByRole('textbox', {name: 'Translation passage 1', exact: true}).fill(typed);
  const signedOut = page.getByRole('dialog', {name: 'Signed out', exact: true});
  await expect(signedOut).toBeVisible();
  await expect(row(page).locator('.save-status')).toContainText('Not saved');
  const place = page.url();
  expect(new URL(place).searchParams.get('project')).toBe(p.project.project_id);

  // Signing in again: the browser still asks before leaving unsaved work, as it does for any page.
  page.on('dialog', dialog => void dialog.accept());
  await page.route(
    url => url.pathname === '/login',
    route => route.fulfill({contentType: 'text/html', body: login})
  );
  // The hosted server redirects to /; a redirect fulfilled here would not pass the route that marks the page hosted.
  await page.route(
    url => url.pathname === '/auth/login',
    route => route.fulfill({contentType: 'text/html', body: '<script>location.replace("/")</script>'})
  );
  await signedOut.getByRole('button', {name: 'Sign in again', exact: true}).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.unroute('**/api/**');
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();

  // The server opens /; Kanava goes back to where the person was, and the text they had not saved is offered back.
  await expect(page).toHaveURL(place);
  await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
  await row(page).getByRole('button', {name: 'Review recovered local draft', exact: true}).click();
  const recovered = page.getByRole('dialog', {name: 'Recover local draft', exact: true});
  await expect(recovered.locator('.translation-preview').last()).toHaveText(typed);
  await recovered.getByRole('button', {name: 'Restore as a new draft', exact: true}).click();
  await expect(recovered).toHaveCount(0);
  await expect
    .poll(
      async () => (await (await page.request.get(`/api/editions/${edition}/segments/1`)).json()).draft?.text
    )
    .toBe(typed);
  // Nothing to return to after that: a later visit to / stays where it is opened.
  expect(await page.evaluate(() => sessionStorage.getItem('kanava-return'))).toBeNull();
});
