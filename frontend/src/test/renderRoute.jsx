/**
 * Render a page inside a data router (needed for the unsaved-changes guard),
 * with simple stand-ins for the other pages it can navigate to.
 */

import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider, useParams, Link } from "react-router-dom";

function ReviewStandIn() {
  const { caseId } = useParams();
  return <p>Review page for {caseId}</p>;
}

export function renderRoute(path, element, { at = path, extraRoutes = [] } = {}) {
  const router = createMemoryRouter(
    [
      { path, element },
      { path: "/dashboard", element: <p>Dashboard page</p> },
      { path: "/elsewhere", element: <p>Elsewhere page</p> },
      ...(path === "/review/:caseId" ? [] : [{ path: "/review/:caseId", element: <ReviewStandIn /> }]),
      ...extraRoutes,
    ],
    { initialEntries: ["/elsewhere", at], initialIndex: 1 },
  );
  return { router, ...render(<RouterProvider router={router} />) };
}

export { Link };
