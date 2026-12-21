import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App } from './App';

const MOCK_USER = {
  user_id: 'USR-MGR-01',
  username: 'ops_manager',
  role: 'OPS_MANAGER',
  linked_customer_id: null,
};

function mockAuthenticatedSession() {
  localStorage.setItem('refund_engine_access_token', 'test-jwt-token');
}

describe('Intelligent Refund Engine Frontend', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('shows Sign-In page when unauthenticated, toggles password visibility, and lands on Retrieval after login', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Incorrect username or password' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ access_token: 'valid-jwt', token_type: 'bearer' }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MOCK_USER), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );

    render(<App />);
    expect(screen.getByRole('heading', { name: 'Intelligent Refund Engine' })).toBeInTheDocument();
    expect(screen.getByText('Intelligent Policy Ingestion and Retrieval')).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Retrieval' })).not.toBeInTheDocument();

    const passwordInput = screen.getByLabelText('Password') as HTMLInputElement;
    expect(passwordInput.type).toBe('password');
    fireEvent.click(screen.getByRole('button', { name: 'Show password' }));
    expect(passwordInput.type).toBe('text');
    fireEvent.click(screen.getByRole('button', { name: 'Hide password' }));
    expect(passwordInput.type).toBe('password');

    // Invalid credentials
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'ops_manager' } });
    fireEvent.change(passwordInput, { target: { value: 'wrong-pass' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Incorrect username or password');
    });

    // Valid credentials -> lands directly on Retrieval
    fireEvent.change(passwordInput, { target: { value: 'valid-pass' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));

    await waitFor(() => {
      expect(
        screen.getByRole('heading', {
          name: 'What would you like to know about the refund policy?',
        }),
      ).toBeInTheDocument();
    });

    const tabs = screen.getAllByRole('tab');
    expect(tabs.map((tab) => tab.textContent)).toEqual(['Retrieval', 'Ingestion']);
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('ops_manager')).toBeInTheDocument();
    expect(localStorage.getItem('refund_engine_access_token')).toBe('valid-jwt');
    expect(fetchSpy).toHaveBeenCalledTimes(3);

    // Sign out returns to Sign-In page
    fireEvent.click(screen.getByRole('button', { name: 'Sign Out' }));
    expect(screen.getByRole('button', { name: 'Sign In' })).toBeInTheDocument();
    expect(localStorage.getItem('refund_engine_access_token')).toBeNull();
  });

  it('supports Sign-Up validation, duplicate error, and redirect to Sign-In on success', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'An account with this email already exists.' }), {
          status: 409,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            user_id: 'USR-CUST-NEW',
            email: 'newuser@example.com',
            username: 'newuser@example.com',
            role: 'CUSTOMER',
            message: 'Account created successfully. Please sign in.',
          }),
          { status: 201, headers: { 'Content-Type': 'application/json' } },
        ),
      );

    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'Sign Up' }));
    expect(screen.getByLabelText('Email Address')).toBeInTheDocument();

    // Invalid email validation
    fireEvent.change(screen.getByLabelText('Email Address'), { target: { value: 'bad-email' } });
    fireEvent.change(screen.getByLabelText('Password', { exact: true }), { target: { value: 'Password1' } });
    fireEvent.change(screen.getByLabelText('Confirm Password', { exact: true }), { target: { value: 'Password1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign Up' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a valid email address.');

    // Mismatched password validation
    fireEvent.change(screen.getByLabelText('Email Address'), { target: { value: 'newuser@example.com' } });
    fireEvent.change(screen.getByLabelText('Confirm Password', { exact: true }), { target: { value: 'Password2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign Up' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match.');

    // Duplicate email from backend
    fireEvent.change(screen.getByLabelText('Confirm Password', { exact: true }), { target: { value: 'Password1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign Up' }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('An account with this email already exists.');
    });

    // Successful registration redirects to Sign-In with success message
    fireEvent.click(screen.getByRole('button', { name: 'Sign Up' }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Sign In' })).toBeInTheDocument();
    });
    expect(screen.getByRole('status')).toHaveTextContent(
      'Account created successfully. Please sign in.',
    );
  });

  it('submits text retrieval on default Retrieval page and shows expandable citations, entities, and relationships', async () => {
    mockAuthenticatedSession();
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MOCK_USER), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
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
    await waitFor(() => {
      expect(screen.getByLabelText('Policy question')).toBeInTheDocument();
    });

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

    fireEvent.click(screen.getByRole('button', { name: /Extracted Entities/i }));
    expect(screen.getByText('Meridian Demo Bank (Bank)')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Knowledge Graph Relationships/i }));
    expect(
      screen.getByText(/Meridian Demo Bank —\[GOVERNED_BY\]→ Payments Oversight Authority/i),
    ).toBeInTheDocument();
  });

  it('displays clear insufficient-evidence feedback and handles 401 session expiry', async () => {
    mockAuthenticatedSession();
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MOCK_USER), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: 'insufficient_evidence',
            answer: 'The policy documents do not mention cryptocurrency staking rewards.',
            advisory: true,
            sources: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Could not validate credentials' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByLabelText('Policy question')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('Policy question'), {
      target: { value: 'What about crypto staking refunds?' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() => {
      expect(screen.getByText('Insufficient Evidence')).toBeInTheDocument();
    });

    // Expired token on next request -> signs out and shows notice on Sign-In page
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Sign In' })).toBeInTheDocument();
    });
    expect(screen.getByRole('status')).toHaveTextContent(/Session expired or invalid/i);
  });

  it('previews, removes, and submits image-only and text-plus-image retrieval queries', async () => {
    mockAuthenticatedSession();
    if (!URL.createObjectURL) {
      Object.defineProperty(URL, 'createObjectURL', {
        writable: true,
        value: vi.fn(() => 'blob:mock-preview'),
      });
    } else {
      vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-preview');
    }
    if (!URL.revokeObjectURL) {
      Object.defineProperty(URL, 'revokeObjectURL', {
        writable: true,
        value: vi.fn(),
      });
    }

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MOCK_USER), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: 'answered',
            answer: 'Image-only match: P04 merchant refunds are eligible within 15 calendar days [S1].',
            advisory: true,
            sources: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: 'answered',
            answer: 'Combined match: P04 refunds apply within 15 calendar days [S1].',
            advisory: true,
            sources: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByLabelText('Policy image')).toBeInTheDocument();
    });

    const imgInput = screen.getByLabelText('Policy image');
    const badImg = new File(['GIF89a'], 'bad.gif', { type: 'image/gif' });
    fireEvent.change(imgInput, { target: { files: [badImg] } });
    expect(screen.getByRole('alert')).toHaveTextContent(/Unsupported image format/i);

    const pngFile = new File(['png-bytes'], 'receipt.png', { type: 'image/png' });
    fireEvent.change(imgInput, { target: { files: [pngFile] } });
    expect(screen.getByAltText('Selected query preview')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove image' }));
    expect(screen.queryByAltText('Selected query preview')).not.toBeInTheDocument();

    fireEvent.change(imgInput, { target: { files: [pngFile] } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() => {
      expect(screen.getByText(/Image-only match: P04 merchant refunds/i)).toBeInTheDocument();
    });
    expect(fetchSpy).toHaveBeenLastCalledWith(
      '/api/v1/agent/policy/query/multimodal',
      expect.objectContaining({ method: 'POST' }),
    );

    fireEvent.change(screen.getByLabelText('Policy question'), {
      target: { value: 'Does this receipt qualify?' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() => {
      expect(screen.getByText(/Combined match: P04 refunds apply/i)).toBeInTheDocument();
    });
  });

  it('uploads a policy document on the Ingestion tab, polls status, and validates files', async () => {
    mockAuthenticatedSession();
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MOCK_USER), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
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
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: 'Ingestion' })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('tab', { name: 'Ingestion' }));

    const input = screen.getByLabelText('Policy Document');
    const badFile = new File(['bad'], 'bad.exe', { type: 'application/octet-stream' });
    fireEvent.change(input, { target: { files: [badFile] } });
    expect(screen.getByRole('alert')).toHaveTextContent(/Unsupported file format/i);

    const file = new File(['%PDF-1.4 demo'], 'refund-policy.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Remove file' }));
    expect(screen.queryByRole('button', { name: 'Remove file' })).not.toBeInTheDocument();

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
});
