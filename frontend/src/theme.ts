import { createTheme } from '@mui/material/styles';

export const designTokens = {
  accent: { main: '#c96e3c', light: '#e58b54', dark: '#9f512c' },
  amber: '#e8bd85',
  dark: {
    background: '#151513', paper: '#1c1c19', raised: '#22221f', border: '#34332e',
    text: '#f0eee8', muted: '#a29f96', subtle: '#77746c',
  },
  light: {
    background: '#f6f4ef', paper: '#fffefa', raised: '#f0ede6', border: '#dedad0',
    text: '#24231f', muted: '#68655d', subtle: '#858178',
  },
  radius: { small: 8, medium: 12, large: 18 },
} as const;

export function makeTheme(mode: 'dark' | 'light') {
  const colors = mode === 'dark' ? designTokens.dark : designTokens.light;
  const accent = mode === 'dark' ? designTokens.accent : { main: '#a44e27', light: '#8a401f', dark: '#743718' };
  return createTheme({
    palette: {
      mode,
      primary: accent,
      secondary: { main: designTokens.amber },
      background: { default: colors.background, paper: colors.paper },
      text: { primary: colors.text, secondary: colors.muted },
      divider: colors.border,
      success: { main: mode === 'dark' ? '#7da887' : '#39754c' },
      error: { main: mode === 'dark' ? '#e18a7b' : '#a43c2b' },
    },
    shape: { borderRadius: designTokens.radius.medium },
    typography: {
      fontFamily: 'Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
      h1: { fontSize: 'clamp(2rem, 4vw, 3.2rem)', fontWeight: 600, letterSpacing: '-.045em', lineHeight: 1.08 },
      h2: { fontSize: '1.5rem', fontWeight: 600, letterSpacing: '-.025em' },
      h3: { fontSize: '1.1rem', fontWeight: 600 },
      body1: { lineHeight: 1.65 },
      button: { textTransform: 'none', fontWeight: 600 },
    },
    components: {
      MuiButton: { styleOverrides: { root: { borderRadius: 10, minHeight: 40, '&:focus-visible': { outline: `2px solid ${accent.light}`, outlineOffset: 2 } } } },
      MuiPaper: { styleOverrides: { root: { backgroundImage: 'none' } } },
      MuiOutlinedInput: { styleOverrides: { root: { borderRadius: 12 } } },
      MuiIconButton: { styleOverrides: { root: { '&:focus-visible': { outline: `2px solid ${accent.light}`, outlineOffset: 2 } } } },
    },
  });
}
