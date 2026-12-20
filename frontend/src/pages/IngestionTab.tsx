import React, { useEffect, useState } from 'react';
import { api, ApiError } from '../services/api';
import type { PolicyIngestionJob } from '../types/api';

const SUPPORTED_EXTENSIONS = '.pdf,.docx,.xlsx,.xlsm';

export const IngestionTab: React.FC = () => {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [job, setJob] = useState<PolicyIngestionJob | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!job || (job.status !== 'QUEUED' && job.status !== 'RUNNING')) {
      return;
    }
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.getIngestionJob(job.job_id);
        setJob(latest);
        if (latest.status === 'FAILED') {
          setError(latest.error_message || 'Document ingestion failed.');
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.detail : 'Unable to check ingestion status.');
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [job]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedFile) {
      setError('Select a supported document before submitting.');
      return;
    }
    setSubmitting(true);
    setError(null);
    setJob(null);
    try {
      const created = await api.ingestDocument(selectedFile);
      setJob(created);
      if (created.status === 'FAILED') {
        setError(created.error_message || 'Document ingestion failed.');
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setError(
          'Authentication required by the ingestion API. Set a valid staff bearer token in localStorage ("refund_engine_access_token") or VITE_API_BEARER_TOKEN.',
        );
      } else {
        setError(err instanceof ApiError ? err.detail : 'Upload failed. Check backend connectivity.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section aria-label="Document Ingestion" className="space-y-5">
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="policy-file" className="block text-sm font-medium text-slate-800">
            Policy Document
          </label>
          <input
            id="policy-file"
            type="file"
            accept={SUPPORTED_EXTENSIONS}
            onChange={(e) => {
              setSelectedFile(e.target.files?.[0] ?? null);
              setError(null);
            }}
            className="mt-2 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-slate-900 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-white hover:file:bg-slate-800"
          />
          <p className="mt-1.5 text-xs text-slate-500">
            Supported formats: PDF, DOCX, XLSX, XLSM
          </p>
        </div>

        <button
          type="submit"
          disabled={submitting || !selectedFile}
          className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {submitting ? 'Submitting...' : 'Upload & Ingest'}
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

      {job && (
        <div
          className={`rounded-lg border px-4 py-3 text-sm ${
            job.status === 'COMPLETED'
              ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
              : job.status === 'FAILED'
                ? 'border-rose-200 bg-rose-50 text-rose-900'
                : 'border-slate-200 bg-slate-50 text-slate-800'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium">{job.filename}</span>
            <span className="rounded-full bg-white/80 px-2.5 py-0.5 text-xs font-semibold">
              {job.status}
            </span>
          </div>
          {job.status === 'COMPLETED' && (
            <p className="mt-1.5 text-xs">
              Ingestion complete: {job.records} record(s), {job.chunks_indexed} chunk(s) indexed.
            </p>
          )}
          {(job.status === 'QUEUED' || job.status === 'RUNNING') && (
            <p className="mt-1.5 text-xs">Processing document in the background...</p>
          )}
          {job.status === 'FAILED' && job.error_message && (
            <p className="mt-1.5 text-xs">{job.error_message}</p>
          )}
        </div>
      )}
    </section>
  );
};
