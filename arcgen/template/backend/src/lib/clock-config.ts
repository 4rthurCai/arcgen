// Compiler-owned: the requirement clock (null = real time). lib/clock.ts applies it to Date.
export const CLOCK: { start: string; mode: "fixed" | "advance" } | null = null;
