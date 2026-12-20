import React, { useState } from 'react';
import { IngestionTab } from './pages/IngestionTab';
import { RetrievalTab } from './pages/RetrievalTab';

type TabKey = 'ingestion' | 'retrieval';

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<TabKey>('ingestion');

  return (
    <div className="min-h-screen bg-slate-50 px-4 py-8 text-slate-900">
      <main className="mx-auto w-full max-w-3xl rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <header className="border-b border-slate-200 pb-4">
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">
            Intelligent Refund Engine
          </h1>
          <nav aria-label="Primary" className="mt-4 flex gap-2">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'ingestion'}
              onClick={() => setActiveTab('ingestion')}
              className={`rounded-lg px-4 py-2 text-sm font-medium transition-colors ${
                activeTab === 'ingestion'
                  ? 'bg-slate-900 text-white'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              Ingestion
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'retrieval'}
              onClick={() => setActiveTab('retrieval')}
              className={`rounded-lg px-4 py-2 text-sm font-medium transition-colors ${
                activeTab === 'retrieval'
                  ? 'bg-slate-900 text-white'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              Retrieval
            </button>
          </nav>
        </header>

        <div className="pt-6">
          {activeTab === 'ingestion' ? <IngestionTab /> : <RetrievalTab />}
        </div>
      </main>
    </div>
  );
};

export default App;
