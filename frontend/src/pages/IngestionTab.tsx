import React, { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  FileText,
  FileUp,
  Loader2,
  X,
} from 'lucide-react';
import { api, ApiError } from '../services/api';
import type { PolicyIngestionJob } from '../types/api';

const SUPPORTED_EXTENSIONS = '.pdf,.docx,.xlsx,.xlsm';
const SUPPORTED_EXT_REGEX = /\.(pdf|docx|xlsx|xlsm)$/i;
const MAX_POLICY_BYTES = 25 * 1024 * 1024;

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export const IngestionTab: React.FC = () => {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [job, setJob] = useState<PolicyIngestionJob | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!job || (job.status !== 'QUEUED' && job.status !== 'RUNNING')) {
      return;
    }
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.getIngestionJob(job.job_id);
        if (cancelled) return;
        setJob(latest);
        if (latest.status === 'FAILED') {
          setError(latest.error_message || 'Document ingestion failed.');
        }
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.detail : 'Unable to check ingestion status.');
      }
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [job]);

  const validateAndSelectFile = (file: File | null) => {
    if (!file) return;
    if (!SUPPORTED_EXT_REGEX.test(file.name)) {
      setError('Unsupported file format. Supported formats: PDF, DOCX, XLSX, XLSM.');
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }
    if (file.size === 0) {
      setError('Selected document is empty.');
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }
    if (file.size > MAX_POLICY_BYTES) {
      setError('Document exceeds the 25 MB upload size limit.');
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }
    setSelectedFile(file);
    setError(null);
  };

  const handleRemoveFile = () => {
    setSelectedFile(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const handleDragOver = (event: React.DragEvent) => {
    event.preventDefault();
    setDragActive(true);
  };

  const handleDragLeave = (event: React.DragEvent) => {
    event.preventDefault();
    setDragActive(false);
  };

  const handleDrop = (event: React.DragEvent) => {
    event.preventDefault();
    setDragActive(false);
    const dropped = event.dataTransfer.files?.[0] ?? null;
    validateAndSelectFile(dropped);
  };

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
      setError(err instanceof ApiError ? err.detail : 'Upload failed. Check backend connectivity.');
    } finally {
      setSubmitting(false);
    }
  };

  const isProcessing =
    submitting || job?.status === 'QUEUED' || job?.status === 'RUNNING';

  return (
    <section aria-label="Document Ingestion" className="mx-auto max-w-3xl space-y-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-semibold tracking-tight text-slate-900">
          Policy Document Ingestion
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Upload banking policy documents (PDF, DOCX, XLSX, XLSM up to 25 MB) to index them for
          retrieval.
        </p>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          <div
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className={`rounded-xl border-2 border-dashed p-6 text-center transition-colors ${
              dragActive
                ? 'border-blue-600 bg-blue-50/50'
                : 'border-slate-300 bg-slate-50/60 hover:border-slate-400'
            }`}
          >
            <FileUp className="mx-auto h-7 w-7 text-slate-400" aria-hidden="true" />
            <label
              htmlFor="policy-file"
              className="mt-3 block cursor-pointer text-sm font-medium text-slate-800"
            >
              <span>Policy Document</span>
            </label>
            <p className="mt-1 text-xs text-slate-500">
              Drag and drop a file here, or choose a document from your computer
            </p>
            <input
              ref={fileInputRef}
              id="policy-file"
              type="file"
              accept={SUPPORTED_EXTENSIONS}
              disabled={isProcessing}
              onChange={(e) => validateAndSelectFile(e.target.files?.[0] ?? null)}
              className="mx-auto mt-3 block max-w-xs text-xs text-slate-600 file:mr-3 file:rounded-md file:border-0 file:bg-slate-900 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-white hover:file:bg-slate-800"
            />
          </div>

          {selectedFile && (
            <div className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs">
              <div className="flex min-w-0 items-center gap-2.5">
                <FileText className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="truncate font-medium text-slate-800">{selectedFile.name}</p>
                  <p className="text-slate-500">{formatBytes(selectedFile.size)}</p>
                </div>
              </div>
              <button
                type="button"
                aria-label="Remove file"
                onClick={handleRemoveFile}
                disabled={isProcessing}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                <X className="h-3 w-3" aria-hidden="true" />
                <span>Remove</span>
              </button>
            </div>
          )}

          <button
            type="submit"
            disabled={isProcessing || !selectedFile}
            className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isProcessing && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
            <span>{isProcessing ? 'Processing...' : 'Upload & Ingest'}</span>
          </button>
        </form>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {job && (
        <div className="rounded-2xl border border-slate-200 bg-white p-5 text-sm shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="break-all font-medium text-slate-900">{job.filename}</span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${
                job.status === 'COMPLETED'
                  ? 'bg-emerald-100 text-emerald-800'
                  : job.status === 'FAILED'
                    ? 'bg-rose-100 text-rose-800'
                    : 'bg-blue-50 text-blue-800'
              }`}
            >
              {(job.status === 'QUEUED' || job.status === 'RUNNING') && (
                <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
              )}
              {job.status === 'COMPLETED' && (
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              )}
              <span>{job.status}</span>
            </span>
          </div>
          {job.status === 'COMPLETED' && (
            <p className="mt-2 text-xs text-slate-600">
              Ingestion complete: {job.records} record(s), {job.chunks_indexed} chunk(s) indexed.
            </p>
          )}
          {(job.status === 'QUEUED' || job.status === 'RUNNING') && (
            <p className="mt-2 text-xs text-slate-500">
              Parsing document, generating embeddings, and updating knowledge graph...
            </p>
          )}
        </div>
      )}
    </section>
  );
};
