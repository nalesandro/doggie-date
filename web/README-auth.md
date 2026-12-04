# Sign-in and email

The app (`web/index.html`) has two auth modes behind one interface:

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
3. **Config**: add `web/config.js`:
   ```js
   window.DOGGIE_CONFIG = {auth: 'supabase', supabaseUrl: 'https://<project>.supabase.co', supabaseAnonKey: '<anon public key>'};
   ```
   and load it before the main script: `<script src="config.js"></script>`. The anon key is designed to be public; row-level security protects the data.
4. **Hosting**: Settings → Pages → deploy from branch `main`, folder `/` (the site needs `web/`, `data/pets.json` and `photos/`; easiest is a small build step that copies them into `docs/`).

Status: the Supabase adapter is written against Supabase's documented REST endpoints but has not yet been run against a live project.
