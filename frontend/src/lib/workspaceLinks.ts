export function focusedCallback(hash: string): string | null {
  return /^#callback=(ESC-(?:M)?\d{1,9})$/i.exec(hash)?.[1].toUpperCase() ?? null;
}

export function focusedRequest(hash: string): string | null {
  return /^#request=([a-zA-Z0-9_.:-]{1,200})$/.exec(hash)?.[1] ?? null;
}
