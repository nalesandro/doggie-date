// Doggie Date settings for the hosted site (GitHub Pages).
// Sign-up stays in demo mode (in-app inbox, no real emails). Activity events go to Supabase so the
// shelter dashboard shows everyone's demo activity. The publishable key is meant to be public.
// The Claude artifact build leaves this file out, so the artifact keeps everything in the browser.
window.DOGGIE_CONFIG = {
  auth: 'demo',
  events: 'supabase',
  supabaseUrl: 'https://kqivdketwqjhajiwgsde.supabase.co',
  supabaseKey: 'sb_publishable_KUe09Py7WcuIXhuOqPdXyw_QRnP58R2',
};
