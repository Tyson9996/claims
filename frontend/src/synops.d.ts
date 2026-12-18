import 'react';

declare module 'react' {
  namespace JSX {
    interface IntrinsicElements {
      'synops-bar': { app?: string; initials?: string; children?: React.ReactNode };
    }
  }
}
