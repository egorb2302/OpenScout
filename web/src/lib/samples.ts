import type { DocumentKind } from "../api/types";

export interface StarterSource {
  key: string;
  kind: DocumentKind;
  title: string;
  description: string;
  content: string;
  source_uri: string;
  metadata: Record<string, unknown>;
}

export const STARTER_SOURCES: StarterSource[] = [
  {
    key: "starter-resume",
    kind: "resume",
    title: "Resume - Synthetic Candidate",
    description: "Two years of backend work with a course-only RAG note",
    source_uri: "training://resume-synthetic-candidate",
    metadata: { language: "en", evidence_type: "resume" },
    content:
      "Synthetic Candidate - Backend and AI Engineering (synthetic profile)\n\nSummary\nJunior backend engineer with two years of commercial experience building TypeScript services and REST APIs.\n\nExperience\n- Freelance contract (2024-2025): built TypeScript and Node.js services with PostgreSQL storage and a React interface.\n- Internal reporting scripts: automated CSV and SQL reports with Python.\n\nSkills\n- TypeScript, JavaScript, Node.js, React, PostgreSQL, SQL, Python (working knowledge).\n- Retrieval-augmented generation (RAG): no commercial experience claimed, completed an introductory course only.\n\nEvidence category: resume. All details are synthetic training data.",
  },
  {
    key: "starter-vacancy",
    kind: "vacancy",
    title: "RAG Engineer - Vector Grove Labs",
    description: "Required Python and RAG, preferred PostgreSQL, remote",
    source_uri: "training://rag-engineer-vector-grove-labs",
    metadata: {
      role: "RAG Engineer",
      employer: "Vector Grove Labs",
      work_mode: "remote",
      posted_at: "2026-11-05",
      language: "en",
    },
    content:
      "Vector Grove Labs is looking for a RAG Engineer to own its knowledge assistant.\n\nRequirements (required):\n- Python: production experience building backend services.\n- RAG: hands-on experience evaluating retrieval-augmented generation pipelines, including retrieval metrics and answer grounding.\n\nPreferred:\n- Experience with PostgreSQL.\n\nResponsibilities:\n- Build retrieval and evaluation tooling for the knowledge assistant.\n- Report retrieval quality metrics to the product team.\n\nWork mode: remote. Posted: 2026-11-05.",
  },
  {
    key: "starter-project",
    kind: "project",
    title: "Project - TaskFlow Board (TypeScript)",
    description: "Kanban board built with TypeScript, React and PostgreSQL",
    source_uri: "training://taskflow-board",
    metadata: { language: "en" },
    content:
      "TaskFlow Board is a personal open-source project written in TypeScript.\n\nWhat I built\n- A kanban board using TypeScript, React and a Node.js API.\n- A PostgreSQL schema with optimistic updates and keyboard navigation.\n- Unit tests and a small continuous integration script.\n\nMy role\n- Sole maintainer: architecture, implementation and documentation.\n\nEvidence category: personal project. Scope: TypeScript, React, Node.js, PostgreSQL. No RAG components are used in this project.",
  },
];
