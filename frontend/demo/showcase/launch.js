// Search the LMS frames and, for a course opened in a new window, its opener.
function findApi(frame) {
  try {
    for (let depth = 0; frame && depth < 32; depth++) {
      if (frame.API_1484_11) return frame.API_1484_11;
      if (frame.parent === frame) break;
      frame = frame.parent;
    }
  } catch { /* A cross-origin parent cannot expose a synchronous SCORM API. */ }
}
const api = findApi(window) || findApi(window.opener);
Scenario.play(api, course, document.documentElement.lang, 'cover.svg');
