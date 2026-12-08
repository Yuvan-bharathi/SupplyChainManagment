import React, { useEffect } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@/core/theme/ThemeContext';
import { AuthProvider, useAuth } from '@/core/auth/AuthContext';
import { RouterProvider, useRouter } from '@/core/router/RouterContext';
import { appQueryClient } from '@/core/query/queryClient';
import { ShellLayout } from '@/app/layouts/ShellLayout';
import { AppRoutes } from '@/app/routes/AppRoutes';
import { LoginView } from '@/app/views/LoginView';
import { GearLoader } from '@/components/feedback/GearLoader';

const LOGIN_PATHS = new Set(['/login', '/app/login', '/sign-in']);

const AppContent: React.FC = () => {
  const { authLoading, isAuthenticated } = useAuth();
  const { pathname, navigate } = useRouter();
  const isLoginPath = LOGIN_PATHS.has(pathname);

  useEffect(() => {
    if (authLoading) return;
    if (!isAuthenticated && !isLoginPath) {
      navigate('/login');
    } else if (isAuthenticated && isLoginPath) {
      navigate('/app/dashboard');
    }
  }, [authLoading, isAuthenticated, isLoginPath, navigate]);

  if (authLoading) {
    return (
      <div className="min-h-screen bg-[var(--bg-canvas)] flex items-center justify-center p-6">
        <GearLoader label="Verifying session & permissions..." />
      </div>
    );
  }

  if (!isAuthenticated) {
    return <LoginView />;
  }

  return (
    <ShellLayout>
      <AppRoutes />
    </ShellLayout>
  );
};

export default function App() {
  return (
    <QueryClientProvider client={appQueryClient}>
      <ThemeProvider>
        <AuthProvider>
          <RouterProvider>
            <AppContent />
          </RouterProvider>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
