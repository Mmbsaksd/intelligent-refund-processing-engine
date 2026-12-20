import React, { useState } from 'react';
import { api, ApiError } from '../services/api';
import type { PolicyQueryResponse } from '../types/api';

export const RetrievalTab: React.FC = () => {
  const [question, setQuestion] = useState('');
  const [result, setResult] = useState<PolicyQueryResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSearch = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) {
      setError('Enter a policy question before searching.');
      return;
    }
    setSearching(true);
    setError(null);
    setResult(null);
    try {
      const response = await api.queryPolicy(trimmed, 5);
      setResult(response);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setError(
          'Authentication required by the retrieval API. Set a valid bearer token in localStorage ("refund_engine_access_token") or VITE_API_BEARER_TOKEN.',
        );
      } else {
        setError(err instanceof ApiError ? err.detail : 'Search failed. Check backend connectivity.');
      }
    } finally {
      setSearching(false);
    }
  };

  return (
    <section aria-label="Policy Retrieval" className="space-y-5">
      <form onSubmit={handleSearch} className="flex flex-col gap-3 sm:flex-row">
        <input
          type="text"
          aria-label="Policy question"
          value={question}
          onChange={(e) => {
            setQuestion(e.target.value);
            if (error) setError(null);
          }}
          placeholder="Ask a refund policy question..."
          className="flex-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-slate-500 focus:outline-none"
        />
        <button
          type="submit"
          disabled={searching}
          className="rounded-lg bg-slate-900 px-5 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {searching ? 'Searching...' : 'Search'}
        </button>
      </form>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {result && (
        <div className="space-y-5">
          <div
            className={`rounded-lg border px-4 py-4 ${
              result.status === 'insufficient_evidence'
                ? 'border-amber-200 bg-amber-50'
                : 'border-slate-200 bg-white'
            }`}
          >
            {result.status === 'insufficient_evidence' ? (
              <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-amber-800">
                Insufficient Evidence
              </p>
            ) : (
              <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Answer
              </p>
            )}
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-slate-900">
              {result.answer}
            </p>
            {result.partial_retrieval && (
              <p className="mt-2 text-xs text-amber-700">
                Partial retrieval ({result.retrieval_mode ?? 'fallback'} mode used).
              </p>
            )}
          </div>

          {result.sources.length > 0 && (
            <div className="space-y-3">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Sources & Citations ({result.sources.length})
              </h2>
              {result.sources.map((src, index) => (
                <div
                  key={src.chunk_id}
                  className="rounded-lg border border-slate-200 bg-white p-4 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-slate-900">
                      [S{index + 1}] {src.source_name ?? 'Policy Document'}
                      {src.locator ? ` · ${src.locator}` : ''}
                    </span>
                  </div>
                  {src.text && (
                    <p className="mt-2 whitespace-pre-wrap text-slate-700">{src.text}</p>
                  )}
                  {src.entities && src.entities.length > 0 && (
                    <div className="mt-3">
                      <p className="font-medium text-slate-600">Entities</p>
                      <div className="mt-1 flex flex-wrap gap-1.5">
                        {src.entities.map((entity, idx) => (
                          <span
                            key={`${entity.name}-${idx}`}
                            className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-800"
                          >
                            {entity.name} ({entity.entity_type})
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {src.relations && src.relations.length > 0 && (
                    <div className="mt-3">
                      <p className="font-medium text-slate-600">Relationships</p>
                      <ul className="mt-1 space-y-0.5 font-mono text-[11px] text-slate-600">
                        {src.relations.map((rel, idx) => (
                          <li key={idx}>
                            {rel.source} —[{rel.relation}]→ {rel.target}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
