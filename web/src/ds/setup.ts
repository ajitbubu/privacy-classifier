// bundle.js reads a global React; this module must be evaluated before it.
//
// The bundle also carries the design system's demo portal
// (ui_kits/pmp-portal/App.jsx), which calls ReactDOM.createRoot(#root) when it
// loads. #root is our app, so a global ReactDOM must NEVER exist: the demo then
// fails inside the bundle's own try/catch and mounts nothing.
import React from "react";

const scope = globalThis as unknown as { React: typeof React; ReactDOM?: unknown };
scope.React = React;
delete scope.ReactDOM;
