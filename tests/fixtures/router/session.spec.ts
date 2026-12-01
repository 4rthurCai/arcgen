import {test, expect} from '../harness/acceptance_fixture.cjs';

test('The authored account routes isolate clients and clear a completed visit', async ({page, browser}) => {
  await page.goto('/');
  const url = new URL(page.url()).origin;
  const guest = await browser.newContext({baseURL:url});
  try {
    const identity = async client => (await (await client.get(url + '/api/identity')).json()).user;
    const data = {username:'taken_traveler', password:'TakenSmoke!2026'};
    expect(await identity(page.request)).toBeNull();
    const bad = await page.request.post('/api/start-visit', {data:{...data, password:'incorrect'}});
    expect(bad.status()).toBe(401);
    expect((await page.request.post('/api/start-visit', {data})).ok()).toBeTruthy();
    await page.reload();
    expect(await identity(page.request)).toEqual({id:1, username:data.username});
    expect(await identity(guest.request)).toBeNull();
    expect((await page.request.post('/api/end-visit')).ok()).toBeTruthy();
    expect(await identity(page.request)).toBeNull();
  } finally {
    await guest.close();
  }
});
