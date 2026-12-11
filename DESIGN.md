# Design the training workspace

## Brand packs

The application and Training Content Studio share a pack under `shared/brand/<pack>/`. `BRAND` selects it; the default is `default`. Names use lowercase letters, digits and hyphens. Missing or incomplete packs fail at build or backend startup.

To add a pack, copy [the default pack](shared/brand/default/) into a new directory. Supply these four files:

| File | Role |
| --- | --- |
| `tokens.css` | Palette, typography and shared component tokens |
| `logo.svg` | Stacked identity for entry pages; default artwork is 414 × 252 |
| `logo-horizontal.svg` | Wide identity for covers, data maintenance and PDFs; default artwork is 450 × 100 |
| `brand.json` | Organization name, title, logo alternative text/size, e-mail footer and Studio theme aliases |

Keep the logo aspect ratio. Set `logo_size` in `brand.json` to the stacked artwork's width and height. For PDFs, use plain SVG paths and text with a viewBox; the renderer also supports the existing embedded PNG/mask format. Unsupported artwork can leave a PDF without its logo. Test the PDF output when adding a pack.

Use the default JSON field names: `organization`, `title`, `logo_alt`, `logo_size`, `email_footer` and `studio_theme_aliases`. The optional `course_id_prefix` controls generated starter-course IDs. Keep artwork rights and any pack-specific guidance in the new pack's README.

Keep every CSS custom property name. Names such as `brand-pink` are stable API names, not a requirement to use that color.

| Tokens | Purpose |
| --- | --- |
| `brand-blue` | Primary structure, links and mail |
| `brand-pink`, `brand-burgundy` | Action accent and its darker variant |
| `brand-cyan` | Decorative highlight |
| `brand-green*`, `brand-brown*` | Success and chart accents |
| `surface`, `canvas`, `surface-muted` | Backgrounds |
| `ink`, `text-secondary`, `text-muted` | Text hierarchy |
| `stroke`, `stroke-subtle`, `focus` | Dividers and keyboard focus |
| `danger`, `warning`, `*-soft` | Semantic states and their pale backgrounds |
| `ms-*` | Microsoft sign-in mark colors, separate from organization colors |

Set `BRAND=<pack>` in the deployment environment. Compose passes it as the `BRAND` build argument to both [Dockerfile](Dockerfile) and [Dockerfile.web](Dockerfile.web), and to backend services at runtime. Rebuild both images after changing packs:

```bash
docker compose build
docker compose up -d --wait
```

Identity access belongs in [frontend/src/brand.ts](frontend/src/brand.ts), [Studio's brand module](vendor/scormly/src/brand.ts) and [training.brand](backend/training/brand.py). General components must not import a specific deployment pack.

## Apply runtime identity

**Settings → Settings** changes organization name and logo without a build. Clearing either restores the pack default. Logos accept PNG, JPEG or WebP, up to 2 MiB and 2048 pixels per side. The server re-encodes them as PNG and stores them in the database.

Runtime logos fit the existing header, cover and PDF spaces while preserving aspect ratio. Runtime names update workspace headings and document title. Runtime identity does not recolor the pack or rewrite already exported course packages.

Guest verification, exam invitations and guest training use the pack's horizontal logo without a second organization-name line. When a pack supplies transparent artwork, preserve its original mask, colors and clear space. Reuse the existing 300px entry-logo width, constrained to the viewport, and retain runtime logo overrides.

Interface languages are English, Traditional Chinese and Spanish. Settings selects the available list unless the server sets `INTERFACE_LANGUAGES`. A single language hides the picker. Authored content remains in its original language.

## Keep controls and text consistent

Use local system font stacks. App titles are 27px, section headings 18px, body text 14px and labels at least 12px. Mobile inputs are at least 16px. Use the existing token scale for spacing, radii and shadows.

Reuse `.page-heading`, `.panel`, `.btn`, tables, `Modal`, badges and navigation. Keep one primary action per section. Use real counts and task labels. Show focus, hover, loading, error, empty and disabled states. Body and action text should meet 4.5:1 contrast. Mobile targets are 44px.

An optional environment label uses a small balanced wrapping warning badge below entry/navigation logos and an edge-to-edge strip under the phone top bar controls when the navigation is closed; an empty label leaves the layout unchanged.

Navigation groups My Training, Training, Exams, Reports, People and Settings by capability. There is no Home: the app opens on My Training, and a course opened by a link or the search shows over it. Tabs wrap on small screens. Put personal next actions on My Training and aggregate reporting under Reports. My Training is one list without group headings: sessions ahead first (earliest first), completed training last; the badge on each card says where it stands.

Exam results return participants to My Training, or to their guest training when that entry grants access. Exam-only guests return to their invitation; previews return to Exams. Offer Retake according to the existing attempt limit and waiting period. Pending results refresh automatically while visible; omit manual refresh and assessment-history buttons. When response review is unavailable, omit that section without an explanatory notice on the entry or result page.

## Write for ordinary readers

Write every label, hint, error and e-mail in concise, formal business English. Say what the person may or must do and what follows, in one or two short sentences. Leave out how the system works: no rounds, graded failures, budgets, queues, stale data or request IDs. For example: "After 2 failed attempts, you must wait 3 days before trying again." Label an exam's opening time **Exam opens at**; the zone abbreviation is enough.

Remove slogans, generic welcome text and explanations of the page layout. Keep instructions when they identify a required action, a restriction, a deadline or a consequence. State exam exit, inactivity and submission rules separately; avoid vague instructions such as "Complete the exam without interruption." In notifications, identify the event, give the relevant details and provide one clearly named action. Do not infer that a training session has ended merely because an exam is available. Keep recipient-facing text separate from internal event names and stored identifiers.

The displayed English is the `en` value in [the catalogue](shared/locales/messages.json). A key may keep earlier wording: change the `en` value and its translations together. Stored reasons, mocked `translate()` calls and the demo's `detail` strings use the key; assertions on visible text use the `en` value.

## Separate editing from publication

Use **Training Content Studio** for the editor. **Save draft** and **Saved locally** describe device storage. **Download backup** is the editable project. **Publish to course** uploads package/source files. **Make available to learners** releases the course afterward.

New Studio courses use the `company` theme preset backed by the selected pack. Existing presets and custom themes remain valid. The editor shell uses the pack while the canvas previews the authored course theme.

Keep course publication, session registration, attendance and exam publication distinct. Show capacity and exceptional registration states clearly. A pending request reserves a seat. Show the server's next permitted attempt time rather than implying that a disabled Retake button is an error.

Show session times in the configured venue zone first, followed by a parenthesized event-date abbreviation, such as `(CST)` or `(CDT)`. Add the current computer's local time on a second line only when the local date/time differs at either endpoint. Compare actual event-date times, not IANA zone names; equivalent zones must not duplicate a row. Omit Venue/System and Central/Eastern headings. Reuse `TimeDisplay`, stacking rows at every width; session date tiles use the venue date. Without a valid venue zone, show only computer time. Date inputs retain their existing computer-zone interpretation and input hint. Notifications follow the same venue-first rule using the saved recipient zone, since mail cannot detect a live device: unknown recipients get only venue time; absent both, use the configured notification zone. Preserve each row's dates, show both abbreviations across a DST transition, and preserve stored UTC schedules and zone metadata. Already-sent mail remains unchanged.

## Use reusable cover artwork

Cover art is independent of course titles and logo overlays. Preserve saved asset IDs. The picker includes illustrated scenes and 100 legacy geometric patterns. New courses and unknown cover IDs use Training classroom.

On the 1200 × 600 scene canvas, keep the subject readable after card/strip cropping and title/logo overlays. The main subject should survive within x 680-1050 and y 150-370. Avoid putting essential content under the title below y 370.

[generate-scene-covers.mjs](frontend/generate-scene-covers.mjs) and [generate-covers.mjs](frontend/generate-covers.mjs) maintain the combined catalog. Do not bake organization names or course titles into reusable art.

## Check a design change

Build both applications and run the relevant frontend/Studio tests. Inspect entry pages, Settings, courses, sessions, exams and Studio at desktop, tablet and phone widths. Check focus, overflow, contrast, logo loading and a mounted path such as `/training/`.

Check all enabled languages. Preview exported course content and sign-in PDFs when changing a pack. See [development checks](docs/DEPLOYMENT.md#develop-locally).
