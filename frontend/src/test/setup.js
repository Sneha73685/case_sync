/**
 * Runs before every frontend test file.
 */

import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
import useStore from "../store/useStore";

afterEach(() => {
  cleanup();
  // The store is shared by the whole application: start every test afresh
  useStore.getState().reset();
  useStore.setState({ cases: [], totalCases: 0, stats: null });
  // The authentication store (store/useAuth.js) is not imported here: it
  // imports the API client, which must stay mockable by each test file.
  // Test files that use it set its state themselves.
});

// React Router's data router builds a fetch Request with an AbortSignal.
// Under jsdom the signal is jsdom's while Request is Node's, and Node
// refuses the mix. The application has no route loaders, so the signal is
// not needed in tests: it is left out.
const NodeRequest = globalThis.Request;
globalThis.Request = class extends NodeRequest {
  constructor(input, init) {
    if (init?.signal) {
      // eslint-disable-next-line no-unused-vars
      const { signal, ...rest } = init;
      super(input, rest);
    } else {
      super(input, init);
    }
  }
};
