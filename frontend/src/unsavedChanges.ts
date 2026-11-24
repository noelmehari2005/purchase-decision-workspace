/** Request the browser's leave/reload warning only while edits could be lost. */
export function protectUnsavedChanges(target: Pick<Window,'addEventListener'|'removeEventListener'>, dirty: boolean) {
  if (!dirty) return () => {}
  const warn = (event: BeforeUnloadEvent) => {
    event.preventDefault()
    // Legacy browsers also require returnValue; browsers supply the dialog text.
    event.returnValue = true
  }
  target.addEventListener('beforeunload', warn)
  return () => target.removeEventListener('beforeunload', warn)
}
/** JSON object property order is not a user edit; array order still matters. */
export function workspaceFingerprint(state: unknown): string {
  return JSON.stringify(state, (_key, value) => value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key,value[key]])) : value)
}

