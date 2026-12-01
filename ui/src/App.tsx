import React from 'react';
import { ThemeProvider } from '@/core/theme/ThemeContext';
import { AuthProvider } from '@/core/auth/AuthContext';
import { RouterProvider } from '@/core/router/RouterContext';
import { ShellLayout } from '@/app/layouts/ShellLayout';
import { AppRoutes } from '@/app/routes/AppRoutes';

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <RouterProvider>
          <ShellLayout>
            <AppRoutes />
          </ShellLayout>
        </RouterProvider>
      </AuthProvider>
    </ThemeProvider>
  );
}
