import { COACH_TRAITS } from '../store/coachTraits'

interface Props {
  value: string | null
  onChange: (id: 'running' | 'receiver' | 'qb') => void
  heading?: string
  note?: string
}

export default function CoachHome({ value, onChange, heading = 'Choose Your Coach', note }: Props) {
  const active = COACH_TRAITS.find((c) => c.id === value)
  return (
    <div className="coach-picker">
      {heading && <div className="banner">{heading}</div>}
      <div className="coach-grid">
        {COACH_TRAITS.map((c) => (
          <button
            type="button"
            key={c.id}
            className={'coach-card' + (c.id === value ? ' active' : '')}
            onClick={() => onChange(c.id)}
          >
            <span className="mult">{c.multiplier}x</span>
            <strong>{c.name}</strong>
            <span className="sub">{c.blurb}</span>
            <span className="tag">{c.positions.join(' / ')}</span>
          </button>
        ))}
      </div>
      <p className="sub center">
        {note ||
          (active
            ? `Selected: ${active.name} — ${active.multiplier}x on ${active.positions.join(' / ')} points. (Locked once confirmed)`
            : 'Pick a coaching style. You can only choose your coach once for this team.')}
      </p>
    </div>
  )
}
