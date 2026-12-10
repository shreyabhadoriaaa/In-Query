import React from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { CssBaseline, ThemeProvider } from '@mui/material';
import App from './App';
import { makeTheme } from './theme';
import './styles.css';

const queryClient = new QueryClient({
  defaultOptions: { mutations: { retry: 0 }, queries: { refetchOnWindowFocus: false } },
});
function Root() {
  const [mode, setMode] = React.useState<'dark' | 'light'>(() =>
    window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  React.useEffect(() => {
    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
    const syncMode = () => setMode(mediaQuery.matches ? 'dark' : 'light');
    const handleChange = (event: MediaQueryListEvent) => setMode(event.matches ? 'dark' : 'light');
    syncMode();
    mediaQuery.addEventListener('change', handleChange);
    return () => mediaQuery.removeEventListener('change', handleChange);
  }, []);
  const theme = React.useMemo(() => makeTheme(mode), [mode]);

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <BrowserRouter>
        <QueryClientProvider client={queryClient}>
          <App mode={mode} onModeChange={setMode} />
        </QueryClientProvider>
      </BrowserRouter>
    </ThemeProvider>
  );
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><Root /></React.StrictMode>,
);
