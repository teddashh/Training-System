import type JSZip from 'jszip'
import { loadJSZip } from '../lib/zip'
import { learnerCourse } from '../lib/units'
import { useCourseStore } from '../store/courseStore'
import { buildManifest, type ScormVersion } from './scormManifest'
import {
  addAssets,
  addPlayer,
  includeMedia,
  addSchemas,
  downloadZip,
  overallPassingScore,
  sanitize,
} from './packageCommon'

// Build and download a SCORM package (1.2 or 2004) for the current course.
export async function buildScormZip(version: ScormVersion = '2004', whole = true): Promise<JSZip> {
  const { course: source, directoryHandle } = useCourseStore.getState()
  const course = learnerCourse(source)
  const zip = new (await loadJSZip())()

  const files = await addPlayer(zip, course, 'scorm.js', version)
  files.push(...(await addAssets(zip, directoryHandle, course)))
  // Package-level control documents: not part of the SCO, so not listed in
  // the resource's <file> entries.
  await addSchemas(zip, version === '2004' ? 'scorm2004' : 'scorm12')

  zip.file(
    'imsmanifest.xml',
    buildManifest(course, files, version, overallPassingScore(course)),
  )

  if (whole) includeMedia(zip)
  return zip
}

export async function exportScorm(version: ScormVersion = '2004'): Promise<string> {
  const zip = await buildScormZip(version, false)
  const { course } = useCourseStore.getState()
  return downloadZip(
    zip,
    `${sanitize(course.title)}-scorm${version === '2004' ? '2004' : '12'}.zip`,
  )
}
