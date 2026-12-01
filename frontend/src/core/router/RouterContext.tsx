import React, { createContext, useContext, useState, useEffect, useCallback, useMemo } from 'react';
import type { CanonicalRoute, RouterContextType, MatchedRoute } from './types';
import { findCanonicalRoute } from './registry';

const RouterContext = createContext<RouterContextType | undefined>(undefined);

interface RouterProviderProps {
  children: React.ReactNode;
  initialPath?: string;
}

export const RouterProvider: React.FC<RouterProviderProps> = ({ children, initialPath }) => {
  // Determine initial path from window location if in browser, redirecting root '/' to '/app/dashboard'
  const getInitialUrl = (): string => {
    if (initialPath) return initialPath;
    if (typeof window !== 'undefined' && window.location) {
      const path = window.location.pathname;
      if (!path || path === '/') {
        const target = `/app/dashboard${window.location.search || ''}`;
        if (window.history) {
          window.history.replaceState({}, '', target);
        }
        return target;
      }
      return path + window.location.search;
    }
    return '/app/dashboard';
  };

  const [currentUrl, setCurrentUrl] = useState<string>(getInitialUrl);

  // Sync state on browser back/forward buttons (popstate)
  useEffect(() => {
    if (typeof window === 'undefined') return;

    const handlePopState = () => {
      const path = window.location.pathname;
      if (!path || path === '/') {
        const target = `/app/dashboard${window.location.search || ''}`;
        window.history.replaceState({}, '', target);
        setCurrentUrl(target);
        return;
      }
      setCurrentUrl(path + window.location.search);
    };

    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, []);

  const navigate = useCallback((to: string, options?: { replace?: boolean }) => {
    setCurrentUrl(to);

    if (typeof window !== 'undefined' && window.history) {
      if (options?.replace) {
        window.history.replaceState({}, '', to);
      } else {
        window.history.pushState({}, '', to);
      }
    }
  }, []);

  const back = useCallback(() => {
    if (typeof window !== 'undefined' && window.history) {
      window.history.back();
    }
  }, []);

  const forward = useCallback(() => {
    if (typeof window !== 'undefined' && window.history) {
      window.history.forward();
    }
  }, []);

  const matched: MatchedRoute = useMemo(() => {
    return findCanonicalRoute(currentUrl);
  }, [currentUrl]);

  const value: RouterContextType = useMemo(
    () => ({
      pathname: matched.pathname,
      search: matched.search,
      params: matched.params,
      matchedRoute: matched.route,
      isNotFound: matched.isNotFound,
      isDeferred: matched.isDeferred,
      navigate,
      back,
      forward,
    }),
    [matched, navigate, back, forward]
  );

  return <RouterContext.Provider value={value}>{children}</RouterContext.Provider>;
};

export const useRouter = (): RouterContextType => {
  const context = useContext(RouterContext);
  if (!context) {
    throw new Error('useRouter must be used within a RouterProvider');
  }
  return context;
};
