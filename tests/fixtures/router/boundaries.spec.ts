import { test, expect, readDownloadBytes } from '../harness/acceptance_fixture.cjs';

test('Download links retain native downloads and the current draft', async ({page}) => {
  await page.goto('/items/a');
  await page.getByLabel('Draft').fill('Keep this draft');
  for (const [name, filename] of [['Download report', 'report.txt'], ['Download named report', 'export.txt']]) {
    const pending = page.waitForEvent('download');
    await page.getByRole('link', {name, exact:true}).click();
    const download = await pending;
    expect(download.suggestedFilename()).toBe(filename);
    expect((await readDownloadBytes(download)).toString()).toBe('Reference: sample\n');
    await expect(page).toHaveURL(/\/items\/a$/);
    await expect(page.getByLabel('Draft')).toHaveValue('Keep this draft');
  }
});

test('Explicit and inherited targets retain native browsing context choice', async ({page}) => {
  await page.goto('/items/a');
  await page.getByLabel('Draft').fill('Original tab');
  for (const inherited of [false, true]) {
    if (inherited) await page.evaluate(() => {
      const base = document.createElement('base'); base.target = '_blank'; document.head.append(base);
    });
    const pending = page.waitForEvent('popup');
    await page.getByRole('link', {name:inherited ? 'Other record' : 'Open another tab', exact:true}).click();
    const popup = await pending;
    try {
      await expect(popup.getByRole('heading', {name:'b', exact:true})).toBeVisible();
      await expect(page).toHaveURL(/\/items\/a$/);
      await expect(page.getByLabel('Draft')).toHaveValue('Original tab');
    } finally { await popup.close(); }
  }
  // An explicit current-context target overrides the inherited base target.
  await page.getByRole('link', {name:'Open current tab', exact:true}).click();
  await expect(page.getByRole('heading', {name:'b', exact:true})).toBeVisible();
  expect(page.context().pages()).toHaveLength(1);
});

test('Cancellation, actual href and external navigation retain anchor semantics', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/items/a');
  await page.getByRole('link', {name:'Cancelled navigation', exact:true}).click();
  await expect(page).toHaveURL(/\/items\/a$/);
  await page.getByRole('link', {name:'Explicit href', exact:true}).click();
  await expect(page.getByRole('heading', {name:'b', exact:true})).toBeVisible();
  await page.route('https://reference.test/**', route => route.fulfill({
    contentType:'text/html', body:'<h1>External document</h1>'
  }));
  await page.getByRole('link', {name:'External reference', exact:true}).click();
  await expect(page).toHaveURL('https://reference.test/example');
  await expect(page.getByRole('heading', {name:'External document', exact:true})).toBeVisible();
  expect(errors).toEqual([]);
});

test('Malformed dynamic paths render fallback while valid encoded values survive', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/items/a');
  for (const name of ['Malformed percent', 'Malformed UTF']) {
    await page.getByRole('link', {name, exact:true}).click();
    await expect(page.getByRole('heading', {name:'Page not found', exact:true})).toBeVisible();
    await page.getByRole('link', {name:'Other record', exact:true}).click();
    await expect(page.getByRole('heading', {name:'b', exact:true})).toBeVisible();
  }
  await page.getByLabel('Workspace').fill('Keep while navigating');
  for (const [name, value] of [['Encoded percent', '100%'], ['Encoded slash', 'first/second'], ['Encoded hash', '#guide']]) {
    await page.getByRole('link', {name, exact:true}).click();
    await expect(page.getByRole('heading', {name:value, exact:true})).toBeVisible();
    await expect(page.getByLabel('Workspace')).toHaveValue('Keep while navigating');
  }
  expect(errors).toEqual([]);
});

test('Unsupported hrefs and modified clicks remain outside client routing', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/items/a');
  // Observe the real React click result, then suppress native navigation in this
  // control so malformed/credential-bearing URLs never leave the local page.
  await page.evaluate(() => {
    (window as any).intercepted = [];
    document.addEventListener('click', event => {
      (window as any).intercepted.push(event.defaultPrevented);
      event.preventDefault();
    });
  });
  for (const name of ['Absent href', 'Unparseable href', 'Userinfo href']) {
    await page.getByText(name, {exact:true}).click();
  }
  for (const options of [{button:1}, {ctrlKey:true}, {metaKey:true}, {shiftKey:true}, {altKey:true}]) {
    await page.getByRole('link', {name:'Other record', exact:true}).dispatchEvent('click', options);
  }
  expect(await page.evaluate(() => (window as any).intercepted)).toEqual(Array(8).fill(false));
  await expect(page).toHaveURL(/\/items\/a$/);
  expect(errors).toEqual([]);
});
