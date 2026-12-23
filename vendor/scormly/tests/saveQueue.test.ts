import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { useCourseStore } from '../src/store/courseStore'
import { cancelScheduledSave, flushSave, hasPendingSave, saveProject, scheduleSave } from '../src/lib/projectService'
import { writeJson } from '../src/lib/fileSystem'

vi.mock('../src/lib/fileSystem', () => ({
  ensurePermission: vi.fn(async () => true),
  writeJson: vi.fn(async () => {}),
}))
vi.mock('../src/lib/projectComments', () => ({saveProjectComments: vi.fn(), hasUnsavedComments: () => false}))

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('window', globalThis)
  useCourseStore.setState({directoryHandle: {} as FileSystemDirectoryHandle, saveState: 'saved'})
})
afterEach(() => {
  cancelScheduledSave()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

test('manual save consumes the outstanding autosave and publishes saving immediately', async () => {
  scheduleSave(1000)
  const written = saveProject()
  const label = useCourseStore.getState().saveState
  await written
  await vi.advanceTimersByTimeAsync(1100)
  await flushSave()
  expect(vi.mocked(writeJson).mock.calls.map(args => args[1])).toEqual(['project.json', '.scormly-history.json'])
  expect(label).toBe('saving')
  expect(hasPendingSave()).toBe(false)
  expect(useCourseStore.getState().saveState).toBe('saved')
})

test('the earlier write cannot report saved for changes still queued or let close skip them', async () => {
  let finish!: () => void
  const wait = new Promise<void>(resolve => { finish = resolve })
  vi.mocked(writeJson).mockImplementationOnce(async () => { await wait })
  const first = saveProject()
  await vi.waitFor(() => expect(writeJson).toHaveBeenCalledTimes(1))
  const close = flushSave()
  const course = {...useCourseStore.getState().course, title:'Revised workshop'}
  useCourseStore.setState({course})
  scheduleSave(1000)
  finish()
  await first
  await close
  expect(hasPendingSave()).toBe(false)
  expect(vi.mocked(writeJson).mock.calls[2]?.[2]).toBe(course)
  expect(useCourseStore.getState().saveState).toBe('saved')
})
