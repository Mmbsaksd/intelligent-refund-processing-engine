import React, { useCallback, useEffect, useState } from 'react';
import { FileUp, Landmark, Loader2, LogOut, Search } from 'lucide-react';
import { IngestionTab } from './pages/IngestionTab';
import { RetrievalTab } from './pages/RetrievalTab';
import { SignInPage } from './pages/SignInPage';
import { SignUpPage } from './pages/SignUpPage';
import {
  api,
  clearStoredToken,
  getStoredToken,
  setUnauthorizedListener,
} from './services/api';
import type { AuthUser } from './types/api';

type TabKey = 'retrieval' | 'ingestion';

function formatRole(role: string): string {
  return role
    .split('_')
    .map((part) => part.charAt(0) + part.slice(1).toLowerCase())
    .join(' ');
}

export const App: React.FC = () => {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checkingAuth, setCheckingAuth] = useState<boolean>(() => Boolean(getStoredToken()));
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [authSuccess, setAuthSuccess] = useState<string | null>(null);
  const [authView, setAuthView] = useState<'signin' | 'signup'>('signin');
  const [activeTab, setActiveTab] = useState<TabKey>('retrieval');

  const loadSession = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setCheckingAuth(false);
      return;
    }
    setCheckingAuth(true);
    try {
      const profile = await api.getCurrentUser();
      setUser(profile);
      setAuthNotice(null);
      setActiveTab('retrieval');
    } catch {
      clearStoredToken();
      setUser(null);
    } finally {
      setCheckingAuth(false);
    }
  }, []);

  useEffect(() => {
    void loadSession();
  }, [loadSession]);

  useEffect(() => {
    setUnauthorizedListener((detail) => {
      setUser(null);
      setAuthNotice(
        detail && detail !== 'Not authenticated'
          ? `Session expired or invalid (${detail}). Please sign in again.`
          : 'Please sign in to continue.',
      );
    });
    return () => setUnauthorizedListener(null);
  }, []);

  const handleSignOut = () => {
    clearStoredToken();
    setUser(null);
    setAuthNotice(null);
    setAuthSuccess(null);
    setAuthView('signin');
    setActiveTab('retrieval');
  };

  if (checkingAuth) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-slate-600">
        <div className="flex items-center gap-2.5 text-sm">
          <Loader2 className="h-4 w-4 animate-spin text-slate-900" aria-hidden="true" />
          <span>Verifying session...</span>
        </div>
      </div>
    );
  }

  if (!user) {
    if (authView === 'signup') {
      return (
        <SignUpPage
          onSuccess={(message) => {
            setAuthNotice(null);
            setAuthSuccess(message);
            setAuthView('signin');
          }}
          onNavigateToSignIn={() => {
            setAuthSuccess(null);
            setAuthView('signin');
          }}
        />
      );
    }
    return (
      <SignInPage
        notice={authNotice}
        successMessage={authSuccess}
        onSuccess={loadSession}
        onNavigateToSignUp={() => {
          setAuthNotice(null);
          setAuthSuccess(null);
          setAuthView('signup');
        }}
      />
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-900 text-white">
              <Landmark className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-semibold tracking-tight text-slate-900 sm:text-lg">
                  Intelligent Refund Engine
                </h1>
                <span className="rounded-full border border-blue-200 bg-blue-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-blue-700">
                  Demo Mode
                </span>
              </div>
              <p className="text-xs text-slate-500">Policy Knowledge &amp; Retrieval</p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="text-right text-xs">
              <p className="font-medium text-slate-800">{user.username}</p>
              <p className="text-slate-500">{formatRole(user.role)}</p>
            </div>
            <button
              type="button"
              onClick={handleSignOut}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Sign Out</span>
            </button>
          </div>
        </div>

        <nav
          aria-label="Primary"
          className="mx-auto flex max-w-5xl gap-1 px-4 sm:px-6"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'retrieval'}
            onClick={() => setActiveTab('retrieval')}
            className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
              activeTab === 'retrieval'
                ? 'border-blue-600 text-slate-900'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            <Search className="h-4 w-4" aria-hidden="true" />
            <span>Retrieval</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'ingestion'}
            onClick={() => setActiveTab('ingestion')}
            className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
              activeTab === 'ingestion'
                ? 'border-blue-600 text-slate-900'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            <FileUp className="h-4 w-4" aria-hidden="true" />
            <span>Ingestion</span>
          </button>
        </nav>
      </header>

      <main className="mx-auto w-full max-w-5xl px-4 py-6 sm:px-6 sm:py-8">
        {activeTab === 'retrieval' ? <RetrievalTab /> : <IngestionTab />}
      </main>
    </div>
  );
};

export default App;
