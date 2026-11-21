// Minimized from the two alerts at lines 77 and 182 of the generated passenger page.
export default function PassengersPage({error, addOpen}) {
  return (
    <AccountShell current="My Passengers">
      {error && <div role="alert">{error}</div>}
      {addOpen && (
        <div>
          <div role="dialog" aria-label="Add new passengers">
            <form>
              {error && <div role="alert">{error}</div>}
            </form>
          </div>
        </div>
      )}
    </AccountShell>
  );
}
