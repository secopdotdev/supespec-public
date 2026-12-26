# Feature Specification: Slugify Utility

## User Scenarios
**US1 — Title to URL slug**: A content editor pastes an article title and gets a URL-safe slug.

## Functional Requirements
- **FR-001 Lowercase Normalization**: The slugify function MUST lowercase all ASCII letters.
- **FR-002 Separator Collapsing**: Runs of whitespace and punctuation MUST collapse to a single hyphen.
- **FR-003 Edge Trimming**: Leading and trailing hyphens MUST be removed.
- **FR-004 Empty Input Handling**: Empty or punctuation-only input MUST return an empty string, never raise.

## Success Criteria
- **SC-001 Round-Trip Stability**: Slugifying an already-slugified string returns it unchanged.
