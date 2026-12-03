export default function HomePage() {
  return (
    <main style={{maxWidth: 480, margin: '48px auto', padding: '0 16px'}}>
      <h1>Argus password auth</h1>
      <p>Сервіс входу Franchuk і read-only Drive proxy для argusnews.online.</p>
      <p>
        Одноразове задання тимчасового пароля: <a href="/setup">/setup</a>
      </p>
      <p>
        Перевірка: <a href="/health">/health</a>
      </p>
    </main>
  );
}
