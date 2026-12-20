import Link from "next/link";
import { ArrowRight } from "lucide-react";

export default function Home() {
  return <main className="landing">
    <header className="landing-head"><Link href="/" className="wordmark">Pursuit</Link><Link className="landing-demo" href="/recorded-demo.html">See a recorded recovery</Link></header>
    <section className="landing-main">
      <div><h1>When plans change, keep everyone in step.</h1><p className="landing-copy">Describe what changed. Pursuit checks the schedule and shows who needs to agree before a replacement takes effect.</p></div>
      <nav className="entry-list" aria-label="Choose your role">
          <Link className="entry-link primary" href="/coordinator.html"><span>I&apos;m coordinating an event</span><span className="entry-arrow"><ArrowRight /></span></Link>
          <Link className="entry-link" href="/participant.html"><span>I&apos;m participating in an event</span><span className="entry-arrow"><ArrowRight /></span></Link>
        <p className="message-meta">Coordinators and participants use separate sign-in sessions.</p>
      </nav>
    </section>
    <footer className="landing-foot"><span>Recorded recovery uses synthetic event details; it does not send live commands.</span><a href="https://github.com/shiv669/Pursuit">Project source</a></footer>
  </main>;
}
