// ESLint (flat config). Lenient to start: the recommended rules, browser globals, and no-unsanitized to keep
// innerHTML and friends behind the sanitizer. Run with `npm run lint`.
import js from '@eslint/js';
import nounsanitized from 'eslint-plugin-no-unsanitized';
import globals from 'globals';

// Libraries the pages load with <script> tags (base.html, shared_map.html).
const pageLibraries = {
  htmx: 'readonly',
  Alpine: 'readonly',
  Swal: 'readonly',
  io: 'readonly',
  bulmaToast: 'readonly',
};

// Classic scripts (no import/export): loaded with a plain <script src>, they share the page's globals.
const classicScripts = [
  'app/static/src/js/activity/board.js',
  'app/static/src/js/character_edit.js',
  'app/static/src/js/companions.js',
  'app/static/src/js/csrf.js',
  'app/static/src/js/inventory_slots.js',
  'app/static/src/js/main.js',
  'app/static/src/js/maps/board_theme.js',
  'app/static/src/js/parties.js',
];

export default [
  {
    ignores: [
      '**/node_modules/**',
      '.venv/**',
      'app/obsolete/**',
      'app/static/vendor/**',
      'app/static/dist/**',
      'app/static/.webassets-cache/**',
      'instance/**',
      // Loaded only by app/obsolete/party.html.
      'app/static/src/js/party.js',
    ],
  },
  js.configs.recommended,
  {
    files: ['**/*.js', '**/*.mjs'],
    plugins: { 'no-unsanitized': nounsanitized },
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: { ...globals.browser, ...pageLibraries },
    },
    rules: {
      'no-unsanitized/method': 'error',
      // rich-content.js copies Markdown and stored HTML through an allowlist; its output may go into innerHTML.
      'no-unsanitized/property': ['error', { escape: { methods: ['richContentHTML', 'inlineContentHTML'] } }],
      'no-unused-vars': ['error', { args: 'none', caughtErrors: 'none', ignoreRestSiblings: true }],
    },
  },
  // Their top-level functions are called from templates (onclick=..., @click=...).
  {
    files: classicScripts,
    languageOptions: { sourceType: 'script' },
    rules: { 'no-unused-vars': ['error', { vars: 'local', args: 'none', caughtErrors: 'none' }] },
  },
  // Values the page's inline <script> sets before these modules run.
  { files: ['app/static/src/js/**'], languageOptions: { globals: { resizeTextarea: 'readonly' } } }, // base.html
  {
    files: ['app/static/src/js/character_view.js'], // character_view.html, companion.html
    languageOptions: {
      globals: { party_id: 'writable', companion_id: 'readonly', character_id: 'readonly', isOwner: 'readonly' },
    },
  },
  {
    files: ['app/static/src/js/party_view.js'],
    languageOptions: { globals: { party_id: 'readonly', joinCode: 'readonly' } },
  },
  { files: ['app/static/src/js/tools.js'], languageOptions: { globals: { data: 'readonly' } } }, // tools.html
  {
    files: ['tests/js/**', 'eslint.config.js', 'scripts/**'],
    languageOptions: { globals: { ...globals.node, ...globals.browser } },
  },
  // Tests import the modules under test from data: URLs.
  { files: ['tests/js/**'], rules: { 'no-unsanitized/method': 'off' } },
];
