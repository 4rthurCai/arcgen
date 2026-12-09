const {chromium, expect} = require(process.argv[3] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless: true});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(process.argv[2]);
    const byLabel = name => page.getByLabel(name, {exact: true});
    const byRole = (role, name) => page.getByRole(role, {name, exact: true});
    await expect(byLabel('Source example')).toHaveText(
      '<form><input type="password" /></form>\n<form noValidate={false}><input type="password" /></form>');
    await expect(byRole('form', 'Application form')).toHaveJSProperty('noValidate', true);
    await expect(byRole('form', 'Native form')).toHaveJSProperty('noValidate', false);
    await expect(byRole('form', 'Spread form')).toHaveJSProperty('noValidate', false);
    for (const name of ['Secret', 'Revealable', 'Unrelated attribute', 'Earlier props'])
      await byRole('textbox', name).fill('Parcel');
    await expect(byRole('note', 'Explicit role')).toHaveCount(1);
    await expect(byRole('note', 'Spread role')).toHaveCount(1);
    await expect(byRole('checkbox', 'Later props')).toHaveCount(1);
    for (const name of ['Mixed control', 'Suggested text', 'Unknown type'])
      await expect(byLabel(name)).not.toHaveAttribute('role');
    await byRole('textbox', 'Secret').fill('');
    await byRole('button', 'Save').click();
    await expect(byRole('status', 'Result')).toHaveText('Application validation ran');
    await byRole('button', 'Toggle visibility').click();
    await expect(byRole('textbox', 'Revealable')).toHaveValue('Parcel');
    await expect(byRole('textbox', 'Revealable')).toHaveAttribute('type', 'text');
    await expect(byRole('checkbox', 'Mixed control')).toHaveCount(1);
    await expect(byRole('combobox', 'Suggested text')).toHaveCount(1);
    if (errors.length) throw new Error(errors.join('\n'));
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
