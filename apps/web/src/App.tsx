import { useQuery } from '@tanstack/react-query'
import { getHealth } from './api/health'
import './App.css'

function App() {
  const health = useQuery({
    queryKey: ['health'],
    queryFn: getHealth,
    retry: 1,
  })

  const connectionLabel = health.isPending
    ? 'Connecting'
    : health.isSuccess
      ? 'API and database connected'
      : 'Backend unavailable'

  return (
    <main>
      <header className="app-header">
        <a className="wordmark" href="/" aria-label="Ordinal home">
          OR<span>D</span>INAL
        </a>
        <div
          className={`connection ${health.isSuccess ? 'connected' : ''}`}
          role="status"
        >
          <span aria-hidden="true" />
          {connectionLabel}
        </div>
      </header>

      <section className="hero">
        <p className="eyebrow">Fantasy intelligence, ordered.</p>
        <h1>Build your board.<br />Control your draft.</h1>
        <p className="lede">
          A league-aware draft room that turns trusted analysis into clear,
          explainable decisions.
        </p>
      </section>

      <section className="capabilities" aria-label="Planned capabilities">
        <article>
          <span>01</span>
          <h2>League-aware rankings</h2>
          <p>Restructure one consensus board around each league’s rules.</p>
        </article>
        <article>
          <span>02</span>
          <h2>Live draft state</h2>
          <p>Track Yahoo, ESPN, or manually entered picks through one model.</p>
        </article>
        <article>
          <span>03</span>
          <h2>Traceable analysis</h2>
          <p>Keep every recommendation connected to its underlying sources.</p>
        </article>
      </section>
    </main>
  )
}

export default App
