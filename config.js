// Doggie Date settings for the hosted site (GitHub Pages).
// The publishable key is meant to be public: row-level security in supabase/schema.sql protects the data.
// The Claude artifact build leaves this file out, so the artifact always runs in demo mode.
window.DOGGIE_CONFIG = {
  auth: 'supabase',
  supabaseUrl: 'https://kqivdketwqjhajiwgsde.supabase.co',
  supabaseKey: 'sb_publishable_KUe09Py7WcuIXhuOqPdXyw_QRnP58R2',
};
