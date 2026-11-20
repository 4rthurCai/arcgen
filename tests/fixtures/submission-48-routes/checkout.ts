// Submission 48. PrestaShop checkout GET handler. Used as parser input.
app.get("/api/checkout", (request, response) => {
  const key = cartKey(request, response);
  const user = currentUser(db, request);
  const state = stateFor(db, key);
  if (user && state.stage === 1) {
    db.prepare("UPDATE checkout_states SET stage = 2, user_id = ? WHERE cart_key = ?").run(user.id, key);
  }
  response.json(payload(db, key, user));
});
