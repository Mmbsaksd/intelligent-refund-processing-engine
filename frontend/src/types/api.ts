export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in?: number;
}

export interface AuthUser {
  user_id: string;
  username: string;
  role: string;
  linked_customer_id?: string | null;
}

export interface RegisterResponse {
  user_id: string;
  email: string;
  username: string;
  role: string;
  message: string;
}

export interface PolicyIngestionJob {
  job_id: string;
  filename: string;
  actor_user_id: string;
  status: 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'FAILED' | string;
  records: number;
  chunks_indexed: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface PolicyEntity {
  name: string;
  entity_type: string;
  description?: string;
  evidence?: string;
}

export interface PolicyRelation {
  source: string;
  relation: string;
  target: string;
  evidence?: string;
}

export interface PolicySource {
  chunk_id: string;
  source_name?: string;
  locator?: string;
  text?: string;
  score?: number;
  vector_score?: number;
  fulltext_score?: number;
  entities?: PolicyEntity[];
  relations?: PolicyRelation[];
}

export interface PolicyQueryResponse {
  status: string;
  answer: string;
  sources: PolicySource[];
  advisory: boolean;
  retrieval_mode?: string;
  partial_retrieval?: boolean;
  diagnostics?: Record<string, unknown>;
}
