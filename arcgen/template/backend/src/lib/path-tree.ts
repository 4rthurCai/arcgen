export type FilePathConflict = {
  /** The existing file's relation to the candidate, not the reverse. */
  kind: 'same' | 'ancestor' | 'descendant';
  path: string;
};

export class InvalidFilePathError extends Error {
  constructor() {
    super('Expected a canonical relative virtual file path');
    this.name = 'InvalidFilePathError';
  }
}

function validate(path: string): void {
  if (typeof path !== 'string' || path.includes('\0')
      || path.split('/').some(segment => !segment || segment === '.' || segment === '..')) {
    throw new InvalidFilePathError();
  }
}

/**
 * Find the first conflict, in iterable order, among files in ONE caller-selected
 * namespace (an array, Set or other iterable, not a single string). Directories
 * are implied by their contained files. An empty explicit
 * directory is not a file; the caller must check those directory records too.
 *
 * Paths are canonical, slash-separated, relative virtual names. InvalidFilePathError
 * rejects empty names/segments, '.'/'..' segments and NUL. Nothing is normalized:
 * case, Unicode, %, _, backslashes and URL-like text are literal. This is not an
 * operating-system path validator. It validates the candidate and visited entries;
 * entries after the first conflict are not visited or validated.
 *
 * 'same' describes identity, not whether an edit is allowed. The caller owns name
 * policy, scope, permissions and atomic validation/writes. No storage is changed.
 */
export function findFilePathConflict(candidate: string, existingFiles: Iterable<string>): FilePathConflict | null {
  validate(candidate);
  if (typeof existingFiles === 'string' || existingFiles instanceof String) {
    throw new TypeError('existingFiles must be a collection of paths, not a single string');
  }
  for (const path of existingFiles) {
    validate(path);
    if (path === candidate) return { kind: 'same', path };
    if (candidate.startsWith(path + '/')) return { kind: 'ancestor', path };
    if (path.startsWith(candidate + '/')) return { kind: 'descendant', path };
  }
  return null;
}
