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

`shelter.html` shows activity from every shelter, with a shelter filter, a date filter, Dog and People views, and a CSV export of every event in the current filter.

- The adopter app records events: `link_requested`, `login`, `app_open`, `session_expired`, `logout`, `profile_completed`, `profile_updated`, `card_view`, `profile_view`, `match`, `pass`, `undo`, `unmatch`, `show_passed_again`, `link_click`, `copy_matches`.
- **Demo mode:** events stay in this browser's localStorage, and the dashboard reads them from there. It can also load and remove sample activity.
- **Supabase mode** (when `config.js` is present and Supabase can be reached):
  - Events go into the `events` table.
  - Events recorded before sign-in wait in a local queue and are sent after the magic-link sign-in.
  - Staff sign in to the dashboard with a magic link. Only emails listed in `public.shelter_staff` can read events (`is_staff()` RLS).
  - To add someone, run this in the SQL editor:
    ```sql
    insert into public.shelter_staff (email, shelter) values ('name@shelter.org', 'muttville');
    ```
- The Claude artifact build leaves out `config.js`, so the artifact always runs in demo mode.
