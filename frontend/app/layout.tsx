import './globals.css';

export const metadata = {
  title: 'RPG Engine',
  description: 'LLM-powered narrative RPG engine',
};

const themeInitScript = `(function(){try{var t=localStorage.getItem('llm_rpg_theme');var d=document.documentElement;if(t==='light'){d.classList.remove('dark');d.dataset.theme='light';}else{d.classList.add('dark');d.dataset.theme='dark';}if(localStorage.getItem('llm_rpg_font_size')==='large'){d.classList.add('text-lg-mode');}}catch(e){}})();`;

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="zh" className="h-full dark antialiased" data-theme="dark" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body className="min-h-full flex flex-col bg-canvas text-ink selection:bg-gold/25 selection:text-ink">
        {children}
      </body>
    </html>
  );
}
