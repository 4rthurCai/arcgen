// Submission 48. 12306 passenger handlers, reduced to the queries and conflict branch. Used as parser input.
app.get("/api/passengers", (request, response) => {
  const userId = requireUser(request, response);
  if (!userId) return;
  const rows = db.prepare("SELECT * FROM passengers WHERE user_id = ? ORDER BY is_holder DESC, id").all(userId) as any[];
  response.json({ passengers: rows.map(dto) });
});

app.post("/api/passengers", (request, response) => {
  const existing = db.prepare("SELECT id FROM passengers WHERE id_number = ?").get(passport);
  if (existing) {
    response.status(409).json({ error: "Passport number already exists." });
    return;
  }
  const info = db.prepare(
    "INSERT INTO passengers (user_id, name, id_type, id_number, mobile, email, nationality, gender, birth_date, passport_expiry, passenger_type, is_holder, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
  ).run(userId, name, "Foreign passport", passport, mobile, email, nationality, gender, birth, expiry, passengerType, 0, nowIso());
});
