import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ImagePlus,
  Loader2,
  Search,
  X,
} from 'lucide-react';
import { api, ApiError } from '../services/api';
import type { PolicyEntity, PolicyQueryResponse, PolicyRelation } from '../types/api';

const ACCEPTED_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/jpg', 'image/webp']);
const ACCEPTED_IMAGE_EXTS = /\.(png|jpe?g|webp)$/i;
const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

export const RetrievalTab: React.FC = () => {
  const [question, setQuestion] = useState('');
  const [selectedImage, setSelectedImage] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [result, setResult] = useState<PolicyQueryResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [sourcesOpen, setSourcesOpen] = useState(true);
  const [entitiesOpen, setEntitiesOpen] = useState(false);
  const [relationsOpen, setRelationsOpen] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!selectedImage) {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(selectedImage);
    setPreviewUrl(url);
    return () => {
      URL.revokeObjectURL(url);
    };
  }, [selectedImage]);

  const uniqueEntities = useMemo<PolicyEntity[]>(() => {
    if (!result) return [];
    const seen = new Set<string>();
    const items: PolicyEntity[] = [];
    for (const src of result.sources) {
      for (const entity of src.entities ?? []) {
        const key = `${entity.name}::${entity.entity_type}`;
        if (!seen.has(key)) {
          seen.add(key);
          items.push(entity);
        }
      }
    }
    return items;
  }, [result]);

  const uniqueRelations = useMemo<PolicyRelation[]>(() => {
    if (!result) return [];
    const seen = new Set<string>();
    const items: PolicyRelation[] = [];
    for (const src of result.sources) {
      for (const rel of src.relations ?? []) {
        const key = `${rel.source}::${rel.relation}::${rel.target}`;
        if (!seen.has(key)) {
          seen.add(key);
          items.push(rel);
        }
      }
    }
    return items;
  }, [result]);

  const handleImageChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] ?? null;
    if (!file) return;

    const validMime = file.type ? ACCEPTED_IMAGE_TYPES.has(file.type.toLowerCase()) : false;
    const validExt = ACCEPTED_IMAGE_EXTS.test(file.name);
    if (!validMime && !validExt) {
      setError('Unsupported image format. Allowed: PNG, JPG, JPEG, WEBP.');
      event.target.value = '';
      return;
    }
    if (file.size === 0) {
      setError('Selected image file is empty.');
      event.target.value = '';
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      setError('Image exceeds the 10 MB size limit.');
      event.target.value = '';
      return;
    }
    setError(null);
    setSelectedImage(file);
  };

  const handleRemoveImage = () => {
    setSelectedImage(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const handleSearch = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed && !selectedImage) {
      setError('Enter a policy question or attach an image before searching.');
      return;
    }
    setSearching(true);
    setError(null);
    setResult(null);
    try {
      const response = selectedImage
        ? await api.queryPolicyMultimodal(trimmed, selectedImage, 5)
        : await api.queryPolicy(trimmed, 5);
      setResult(response);
      setSourcesOpen(true);
      setEntitiesOpen(false);
      setRelationsOpen(false);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : 'Search failed. Check backend connectivity.',
      );
    } finally {
      setSearching(false);
    }
  };

  const isInsufficient = result?.status === 'insufficient_evidence';

  return (
    <section aria-label="Policy Retrieval" className="mx-auto max-w-3xl space-y-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-semibold tracking-tight text-slate-900">
          What would you like to know about the refund policy?
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Ask a policy question, attach a receipt or payment screenshot, or combine both.
        </p>

        <form onSubmit={handleSearch} className="mt-4 space-y-3">
          <div className="flex flex-col gap-2.5 sm:flex-row">
            <input
              type="text"
              aria-label="Policy question"
              value={question}
              onChange={(e) => {
                setQuestion(e.target.value);
                if (error) setError(null);
              }}
              disabled={searching}
              placeholder="e.g. What is the refund window and ceiling for P04 payments?"
              className="flex-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/15 disabled:bg-slate-50"
            />
            <button
              type="submit"
              disabled={searching}
              className="inline-flex items-center justify-center gap-2 rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {searching ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Search className="h-4 w-4" aria-hidden="true" />
              )}
              <span>{searching ? 'Searching...' : 'Search'}</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100">
              <ImagePlus className="h-3.5 w-3.5 text-slate-600" aria-hidden="true" />
              <span>Attach Image (PNG, JPG, WEBP)</span>
              <input
                ref={fileInputRef}
                type="file"
                aria-label="Policy image"
                accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
                onChange={handleImageChange}
                disabled={searching}
                className="sr-only"
              />
            </label>
            {selectedImage && (
              <span className="text-xs text-slate-500">
                {selectedImage.name} ({Math.max(1, Math.round(selectedImage.size / 1024))} KB)
              </span>
            )}
          </div>

          {selectedImage && previewUrl && (
            <div className="flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
              <img
                src={previewUrl}
                alt="Selected query preview"
                className="h-20 w-20 rounded-lg border border-slate-200 bg-white object-cover"
              />
              <div className="flex flex-1 flex-col gap-1 text-xs">
                <span className="break-all font-medium text-slate-800">{selectedImage.name}</span>
                <span className="text-slate-500">
                  {Math.max(1, Math.round(selectedImage.size / 1024))} KB
                </span>
                <div>
                  <button
                    type="button"
                    aria-label="Remove image"
                    onClick={handleRemoveImage}
                    disabled={searching}
                    className="mt-1 inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                    <span>Remove</span>
                  </button>
                </div>
              </div>
            </div>
          )}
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

      {searching && (
        <div className="flex items-center justify-center gap-2.5 rounded-2xl border border-slate-200 bg-white px-6 py-10 text-sm text-slate-600 shadow-sm">
          <Loader2 className="h-4 w-4 animate-spin text-blue-600" aria-hidden="true" />
          <span>Retrieving policy evidence and generating grounded answer...</span>
        </div>
      )}

      {!result && !searching && !error && (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white/60 px-6 py-8 text-center text-xs text-slate-500">
          Answers are grounded directly in indexed banking policy documents and enriched with
          knowledge graph entities and relationships.
        </div>
      )}

      {result && (
        <div className="space-y-4">
          <div
            className={`rounded-2xl border p-6 shadow-sm ${
              isInsufficient
                ? 'border-amber-200 bg-amber-50/70'
                : 'border-slate-200 bg-white'
            }`}
          >
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              {isInsufficient ? (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-900">
                  <AlertCircle className="h-3.5 w-3.5 text-amber-700" aria-hidden="true" />
                  <span>Insufficient Evidence</span>
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-800">
                  <CheckCircle2 className="h-3.5 w-3.5 text-blue-600" aria-hidden="true" />
                  <span>Grounded Answer</span>
                </span>
              )}
              {result.partial_retrieval && (
                <span className="text-xs text-amber-700">
                  Partial retrieval ({result.retrieval_mode ?? 'fallback'} mode)
                </span>
              )}
            </div>

            <p className="whitespace-pre-wrap text-[15px] leading-relaxed text-slate-900">
              {result.answer}
            </p>
          </div>

          {result.sources.length > 0 && (
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              <button
                type="button"
                aria-expanded={sourcesOpen}
                onClick={() => setSourcesOpen((prev) => !prev)}
                className="flex w-full items-center justify-between px-5 py-3.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-700 hover:bg-slate-50"
              >
                <span>Sources &amp; Citations ({result.sources.length})</span>
                {sourcesOpen ? (
                  <ChevronDown className="h-4 w-4 text-slate-400" aria-hidden="true" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
                )}
              </button>
              {sourcesOpen && (
                <div className="divide-y divide-slate-100 border-t border-slate-100">
                  {result.sources.map((src, index) => (
                    <div key={src.chunk_id} className="p-4 text-xs">
                      <p className="break-all font-semibold text-slate-900">
                        [S{index + 1}] {src.source_name ?? 'Policy Document'}
                        {src.locator ? ` · ${src.locator}` : ''}
                      </p>
                      {src.text && (
                        <p className="mt-1.5 whitespace-pre-wrap break-words leading-relaxed text-slate-700">
                          {src.text}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {uniqueEntities.length > 0 && (
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              <button
                type="button"
                aria-expanded={entitiesOpen}
                onClick={() => setEntitiesOpen((prev) => !prev)}
                className="flex w-full items-center justify-between px-5 py-3.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-700 hover:bg-slate-50"
              >
                <span>Extracted Entities ({uniqueEntities.length})</span>
                {entitiesOpen ? (
                  <ChevronDown className="h-4 w-4 text-slate-400" aria-hidden="true" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
                )}
              </button>
              {entitiesOpen && (
                <div className="flex flex-wrap gap-1.5 border-t border-slate-100 p-4">
                  {uniqueEntities.map((entity, idx) => (
                    <span
                      key={`${entity.name}-${idx}`}
                      className="break-words rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-800"
                    >
                      {entity.name} ({entity.entity_type})
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {uniqueRelations.length > 0 && (
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              <button
                type="button"
                aria-expanded={relationsOpen}
                onClick={() => setRelationsOpen((prev) => !prev)}
                className="flex w-full items-center justify-between px-5 py-3.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-700 hover:bg-slate-50"
              >
                <span>Knowledge Graph Relationships ({uniqueRelations.length})</span>
                {relationsOpen ? (
                  <ChevronDown className="h-4 w-4 text-slate-400" aria-hidden="true" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
                )}
              </button>
              {relationsOpen && (
                <ul className="space-y-1.5 border-t border-slate-100 p-4 break-words font-mono text-xs text-slate-700">
                  {uniqueRelations.map((rel, idx) => (
                    <li key={idx}>
                      {rel.source} —[{rel.relation}]→ {rel.target}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
