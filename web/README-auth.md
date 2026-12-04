# Sign-in and email

The app (`index.html` at the repo root) has two auth modes behind one interface:

| Mode | What happens | When |
|---|---|---|
| `demo` (default) | Magic-link emails appear in an in-app "Demo inbox"; accounts, profiles and swipes live in this browser's localStorage. | Claude artifact preview, demos |
| `supabase` | Real emails via Supabase Auth; profiles and swipes stored in a `profiles` table with row-level security. | Real users |

Rules the app enforces in both modes (from the spec):
- New email: **Welcome** email → magic link → swipe-through profile → deck.
- Known email, or session expired, or new device: **Welcome back** email → magic link → straight to the deck.
- A session lasts **30 days** from the magic-link sign-in (`sessionDays` in config). Links work once and expire in 60 minutes.

## Turning on real email (about 20 minutes, one time)

The Claude artifact can't call outside services, so real email needs the app hosted somewhere else. GitHub Pages works and doesn't need a workflow file.

1. **Supabase**: create a free project at supabase.com.
   - SQL editor → run `supabase/schema.sql`.
   - Authentication → URL configuration: set Site URL to the Pages URL, and add it under Redirect URLs.
   - Authentication → Emails: paste `supabase/email-templates/welcome.html` into "Confirm signup" and `welcome-back.html` into "Magic Link" (subjects are in each file's first line).
2. **Email sending**: Supabase's built-in sender only delivers to your own team's addresses and is heavily rate-limited, so add custom SMTP (Authentication → SMTP). Resend's free tier works; it needs a domain you control for the From address.
3. **Config**: add `config.js`:
   ```js
   window.DOGGIE_CONFIG = {auth: 'supabase', supabaseUrl: 'https://<project>.supabase.co', supabaseAnonKey: '<anon public key>'};
   ```
   in the repo root, and load it before the main script: `<script src="config.js"></script>`. The anon key is designed to be public; row-level security protects the data.
4. **Hosting**: GitHub Pages serves the repo root (see README).

Status: the Supabase adapter is written against Supabase's documented REST endpoints but has not yet been run against a live project.

## Shelter dashboard (`shelter.html`)

You open it from Profile > Demo tools > Shelter dashboard. If someone goes to the URL directly, they're sent back to the app. That's a convenience, not access control.

It shows activity from every shelter, with:
- a filter by shelter and by date,
- Dogs and People views,
- a CSV export of every event in the current filter.

**Current setup (Dec 2026)**
- `config.js` sets `auth: 'demo'`: sign-up uses the in-app demo inbox and sends no real emails.
- It also sets `events: 'supabase'`, so activity goes to the Supabase `events` table using the public key.
- `supabase/demo.sql` lets the public key add and read events, and loads 14 synthetic people (marked `data.sample = true`).
- Anyone who has the public key can read demo events. Use made-up emails.

**The Claude artifact** leaves out `config.js`, so events stay in the browser's localStorage. Its dashboard can load and remove sample activity locally.

**Real sign-in later**
1. Set `auth: 'supabase'` in `config.js`.
2. Set up custom SMTP.
3. Remove the anon policies from `demo.sql`.
4. Add staff emails to `public.shelter_staff`. Reads are then limited by `is_staff()`.

**Event types:** `link_requested`, `login`, `app_open`, `session_expired`, `logout`, `profile_completed`, `profile_updated`, `card_view`, `profile_view`, `match`, `pass`, `undo`, `unmatch`, `show_passed_again`, `link_click`, `copy_matches`.
