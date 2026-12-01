export const metadata = {
  title: 'Argus password auth',
  referrer: 'no-referrer',
};

export default function RootLayout({children}) {
  return (
    <html lang="uk">
      <body style={{margin: 0, fontFamily: 'system-ui, sans-serif', background: '#f4f7fb', color: '#14213a'}}>
        {children}
      </body>
    </html>
  );
}
