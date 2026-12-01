/**
 * Authoritative Theme Tokens - Exported for TypeScript / Canvas / Dynamic Charting
 * Matches theme.css (Frontend_Theme/theme.css)
 */
export const THEME_TOKENS = {
  colors: {
    brandPurple: '#6f3dba',
    brandBlue: '#4d8eeb',
    brandOrange: '#f58a3a',
    brandNavy: '#1f2f59',
    brandWhite: '#ffffff',
    brandBg: '#fcfcfe',
    brandBlueSoft: '#eaf4ff',
    brandPurpleSoft: '#f3eeff',
    brandPeachSoft: '#fff2eb',
    sky: '#7fb0f2',
    cyan: '#31b7c3',
  },
  text: {
    primary: 'var(--text-primary)',
    secondary: 'var(--text-secondary)',
    muted: 'var(--text-muted)',
    onAccent: 'var(--on-accent)',
    mutedInk: 'var(--muted-ink)',
  },
  depthRamp: [
    '#e45c72', // Depth 0
    '#6f3dba', // Depth 1
    '#4d8eeb', // Depth 2
    '#f58a3a', // Depth 3
    '#31b7c3', // Depth 4
    '#b88943', // Depth 5
    '#8a63d2', // Depth 6
    '#3e7bc4', // Depth 7
  ],
  charts: {
    c1: 'var(--chart-c1)',
    c2: 'var(--chart-c2)',
    c3: 'var(--chart-c3)',
    c4: 'var(--chart-c4)',
  },
} as const;

export type ThemeMode = 'light' | 'dark';
