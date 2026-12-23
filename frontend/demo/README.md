# Training System demo

The real frontend with synthetic people and an in-browser API. No backend or credentials are needed.
Uses the default brand only. State persists in this tab until the next day. Reset starts over. The language choice stays, as in the product.
Open the gallery as Administrator or choose Learner or Teaching staff in the demo bar. Each role has separate activity. **Open workspace** takes you to My Training. Use **SCORM** in the bar to return to the gallery.
Sign out to see the sign-in page. Any username and password work; known demo users select that person.
On the public registration page, use the bar to sign in as Administrator or Learner.

## Take a course and review its exam

Open [The missing twelve](https://teddashh.github.io/Training-System/demo/?lang=en&course=handover) or change `course` to `payments`, `ai` or `digital-tools`. The optional `lang` accepts `en`, `zh-TW` and `es`. You can change language without losing your answer.

1. Choose **Learner**. In the first lesson, adjust the cart count to 108 and check the inspection log. Follow all three worked examples. Use **Save and close** to pause and resume.
2. Read the job checklist. **Guided practice** provides feedback and a recovery exercise if you miss the second decision. All practice interactions have zero weight. You can skip practice and still complete the course.
3. Choose **Complete course**, then **Save and close**. Open **Review exam rules** on that card. Each learner unlocks their own paper. Allow ten minutes for five questions worth 20 points each. The pass mark is 80 points. Each learner has up to two attempts. Questions and options are shuffled.
4. Submit and review the result. Return to the gallery for **My SCORM activity**. As Administrator, open **Class activity** to comment on the learner’s session. Switch back to read the feedback.
5. Choose **SCORM Course ZIP** to download the current language. The package reports completion, progress and practice interactions without a score. The separate exam belongs to the demo platform. In your own LMS, upload the course, review the content and assign a separate assessment.

The demo runs the same SCORM 2004 runtime and reporting components as the application. It stores synthetic results in session storage and grades the sample papers in the browser. Use a server with access controls for real assessments. A storage warning means reloading may discard work. Avoid entering personal information.

## Edit a course and exam

Open [Settings in the demo](https://teddashh.github.io/Training-System/demo/?route=%2FTraining-System%2Fdemo%2Fsettings) as Administrator and select **Browse courses**. Choose Taiwan or the United States, preview the answer explanations and add drafts. Each new paper opens through the course after the learner completes it. Under **Course settings → Course assessment**, use **Open this exam after course completion** to change that link. Reopening the same catalogue marks imported courses as already added. Use **Reset** to start over. Changes expire when the tab closes or the demo reloads on another day.

## Build and test

Install the frontend dependencies and put Python 3.10 or newer on the path. Vite invokes `scripts/build_showcase.py` to produce twelve single-SCO archives in `frontend/dist-demo/courses/`. Each contains the activity, artwork, runtime adapter, manifest, schemas and license. Run the browser test against the isolated demo LMS used by CI.

```sh
cd frontend
export PATH="$HOME/.local/bin:$PATH"
npm run build:demo
npm run test:unit
npx playwright test e2e/showcase.spec.ts
```

`DEMO_BASE` defaults to `/Training-System/demo/`; set it to another absolute path ending in `/` if needed.
Copy **the contents** of `frontend/dist-demo/` into `demo/` on the `gh-pages` branch, then publish that branch.
Keep the existing project page. In the site's root `404.html`, add this external script:

```html
<script src="/Training-System/demo/redirect.js"></script>
```

The script restores nested routes, queries and fragments; it ignores paths outside the demo.
Workshop registration: `/Training-System/demo/register#demo-forklift-link`.
The gallery ZIPs are available in the static build. Studio and unsupported server operations display a notice. Essays await review.
