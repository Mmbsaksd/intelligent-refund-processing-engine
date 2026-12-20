import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App } from './App';

describe('Intelligent Refund Engine Frontend', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('renders only the application title and Ingestion / Retrieval tabs', () => {
    render(<App />);
    expect(screen.getByRole('heading', { name: 'Intelligent Refund Engine' })).toBeInTheDocument();
    const tabs = screen.getAllByRole('tab');
    expect(tabs.map((tab) => tab.textContent)).toEqual(['Ingestion', 'Retrieval']);
    expect(screen.queryByText(/Dashboard/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Approval Queue/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Audit History/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/GitHub/i)).not.toBeInTheDocument();
  });

  it('uploads a policy document and displays completed ingestion status', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            job_id: 'ING-101',
            filename: 'refund-policy.pdf',
            actor_user_id: 'USR-MGR-01',
            status: 'QUEUED',
            records: 0,
            chunks_indexed: 0,
            error_message: null,
            created_at: '2026-12-21T00:00:00Z',
            updated_at: '2026-12-21T00:00:00Z',
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            job_id: 'ING-101',
            filename: 'refund-policy.pdf',
            actor_user_id: 'USR-MGR-01',
            status: 'COMPLETED',
            records: 1,
            chunks_indexed: 2,
            error_message: null,
            created_at: '2026-12-21T00:00:00Z',
            updated_at: '2026-12-21T00:00:05Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );

    render(<App />);
    const input = screen.getByLabelText('Policy Document');
    const file = new File(['%PDF-1.4 demo'], 'refund-policy.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Upload & Ingest' }));

    await waitFor(() => {
      expect(screen.getByText('QUEUED')).toBeInTheDocument();
    });
    await waitFor(
      () => {
        expect(screen.getByText('COMPLETED')).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.getByText(/2 chunk\(s\) indexed/i)).toBeInTheDocument();
  });

  it('shows a clear error message when ingestion fails', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Policy document content does not match its file type' }), {
        status: 415,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    render(<App />);
    const input = screen.getByLabelText('Policy Document');
    const badFile = new File(['not a pdf'], 'bad.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [badFile] } });
    fireEvent.click(screen.getByRole('button', { name: 'Upload & Ingest' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Policy document content does not match its file type',
      );
    });
  });

  it('submits a policy question and displays answer, citations, entities, and relationships', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: 'answered',
          answer: 'P04 merchant refunds are eligible within 15 calendar days [S1].',
          advisory: true,
          sources: [
            {
              chunk_id: 'chk-1',
              source_name: 'test_refund_policy_e2e.pdf',
              locator: 'page:1',
              text: 'P04 bill and merchant payments are refundable within 15 calendar days.',
              entities: [{ name: 'Meridian Demo Bank', entity_type: 'Bank' }],
              relations: [
                {
                  source: 'Meridian Demo Bank',
                  relation: 'GOVERNED_BY',
                  target: 'Payments Oversight Authority',
                },
              ],
            },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    render(<App />);
    fireEvent.click(screen.getByRole('tab', { name: 'Retrieval' }));
    fireEvent.change(screen.getByLabelText('Policy question'), {
      target: { value: 'What is the refund window for P04?' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() => {
      expect(
        screen.getByText(/P04 merchant refunds are eligible within 15 calendar days/i),
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/\[S1\] test_refund_policy_e2e\.pdf · page:1/i)).toBeInTheDocument();
    expect(screen.getByText('Meridian Demo Bank (Bank)')).toBeInTheDocument();
    expect(
      screen.getByText(/Meridian Demo Bank —\[GOVERNED_BY\]→ Payments Oversight Authority/i),
    ).toBeInTheDocument();
  });

  it('displays clear insufficient-evidence feedback when no answer is supported', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: 'insufficient_evidence',
          answer: 'The policy documents do not mention cryptocurrency staking rewards.',
          advisory: true,
          sources: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    render(<App />);
    fireEvent.click(screen.getByRole('tab', { name: 'Retrieval' }));
    fireEvent.change(screen.getByLabelText('Policy question'), {
      target: { value: 'What about crypto staking refunds?' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() => {
      expect(screen.getByText('Insufficient Evidence')).toBeInTheDocument();
    });
    expect(
      screen.getByText(/do not mention cryptocurrency staking rewards/i),
    ).toBeInTheDocument();
  });
});
