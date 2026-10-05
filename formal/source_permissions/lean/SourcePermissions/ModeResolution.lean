/-
The effective enforcement mode of a BigQuery registry row
(src/source_access/modes.py: mode_in_view, physical_target,
passthrough_physical_targets, shared_passthrough_ids, _resolve, used through
EnforcementSnapshot.resolution / ModeResolver.mode).

`own` is a row's mode before sharing (table override, else its connection,
else the default connection, else service). `target` is physical_target():
(project or default project, dataset, table), lower-cased; `proj = none`
when the data project cannot be resolved, which matches any project.

Only rows whose own mode resolves are modelled. A row whose own mode cannot be
resolved (EnforcementUnresolvable) gets no mode in _resolve: it and every row
sharing its target are refused, which is stricter than passthrough, so the
theorems below still bound what reads as service.

What is proved here is the decision rule only. Its security depends on one
assumption no proof here can reach: physical_target is a sound
over-approximation of BigQuery's own name resolution (two rows BigQuery
reads as the same table always `matches`). A project given as a number is
the known exception, and the service-statement check refuses it.
-/

inductive Mode where
  | service
  | passthrough
deriving DecidableEq, Repr

structure Target where
  proj : Option String
  ds : String
  tbl : String
deriving DecidableEq, Repr

structure Row where
  id : Nat
  own : Mode
  target : Option Target
deriving Repr

def Target.matches (a b : Target) : Bool :=
  a.ds == b.ds && a.tbl == b.tbl && (a.proj.isNone || b.proj.isNone || a.proj == b.proj)

def sharesWith (r p : Row) : Bool :=
  match r.target, p.target with
  | some a, some b => decide (p.own = .passthrough) && p.id != r.id && Target.matches a b
  | _, _ => false

def effective (rows : List Row) (r : Row) : Mode :=
  if r.own = .passthrough then .passthrough
  else if rows.any (fun p => sharesWith r p) then .passthrough
  else r.own

/-- A row whose own mode is passthrough protects its physical target: no
other row over a matching target reads as service. -/
theorem protected_target_never_service (rows : List Row) (r p : Row) (a b : Target)
    (hp : p ∈ rows) (hown : p.own = .passthrough) (hne : p.id ≠ r.id)
    (ha : r.target = some a) (hb : p.target = some b) (hm : Target.matches a b = true) :
    effective rows r = .passthrough := by
  unfold effective
  by_cases h : r.own = .passthrough
  · simp [h]
  · have hany : rows.any (fun q => sharesWith r q) = true := by
      apply List.any_eq_true.mpr
      refine ⟨p, hp, ?_⟩
      simp [sharesWith, ha, hb, hown, hm, hne]
    simp [h, hany]

/-- Registering a row never moves an existing row from passthrough to
service, which is why registration skips the widen check. -/
theorem register_never_widens (rows : List Row) (n r : Row)
    (h : effective rows r = .passthrough) :
    effective (n :: rows) r = .passthrough := by
  unfold effective at *
  by_cases ho : r.own = .passthrough
  · simp [ho]
  · simp only [ho] at h ⊢
    by_cases ha : rows.any (fun p => sharesWith r p) = true
    · simp [List.any_cons, ha]
    · simp only [ha] at h
      cases hr : r.own with
      | service => rw [hr] at h; cases h
      | passthrough => exact absurd hr ho

/-- Sharing is one step (only rows whose OWN mode is passthrough protect a
target), and `matches` is not transitive once a project is unknown. Yet the
rule still never leaves a service row over a protected target: the witness
below has a row with an unknown project drawn into passthrough by `b`, while
`c` (another project) correctly stays service. -/
def pa : Row := ⟨1, .service, some ⟨none, "ds", "t"⟩⟩
def pb : Row := ⟨2, .passthrough, some ⟨some "p1", "ds", "t"⟩⟩
def pc : Row := ⟨3, .service, some ⟨some "p2", "ds", "t"⟩⟩

example : effective [pa, pb, pc] pa = .passthrough := by decide
example : effective [pa, pb, pc] pc = .service := by decide

/-- Raising one row's own mode to passthrough never lowers any row's
effective mode (the "more passthrough is never wider" monotonicity the widen
check relies on). -/
def raise (q : Nat) (x : Row) : Row :=
  if x.id = q then { x with own := .passthrough } else x

theorem sharesWith_raise (q : Nat) (r p : Row) (h : sharesWith r p = true) :
    sharesWith r (raise q p) = true := by
  unfold raise
  by_cases hq : p.id = q
  · simp only [hq]
    unfold sharesWith at h ⊢
    cases hrt : r.target <;> cases hpt : p.target <;> simp_all
  · simp [hq, h]

theorem raise_monotone (rows : List Row) (q : Nat) (r : Row)
    (h : effective rows r = .passthrough) :
    effective (rows.map (raise q)) (raise q r) = .passthrough := by
  unfold effective at *
  by_cases hr : (raise q r).own = .passthrough
  · simp [hr]
  · have hrq : r.id ≠ q := by
      intro e; apply hr; simp [raise, e]
    have hrr : raise q r = r := by simp [raise, hrq]
    rw [hrr] at hr ⊢
    simp only [hr] at h ⊢
    by_cases ha : rows.any (fun p => sharesWith r p) = true
    · obtain ⟨p, hp, hs⟩ := List.any_eq_true.mp ha
      have : (rows.map (raise q)).any (fun p => sharesWith r p) = true := by
        apply List.any_eq_true.mpr
        exact ⟨raise q p, List.mem_map_of_mem hp, sharesWith_raise q r p hs⟩
      simp [this]
    · simp only [ha] at h
      exact absurd h hr
