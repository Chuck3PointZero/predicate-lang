;;; Test domains for stage 2, written for this port (not SHOP3 code except where a case says it loads
;;; a SHOP3 example file). Each domain is run on real SHOP3 by run_cases.lisp; the port is checked
;;; against the recorded output (cases-4.3.1.txt).
(in-package :shop-user)

;; ---- binding order: two separate methods, as in the SHOP 1.6 port's "order" toy domain ----
(defdomain order
  ((:method (pick) ((p ?x) (eval t) (q ?y) (r ?z)) ((!use ?x ?y ?z)))
   (:method (pick) (:first (q ?y) (p ?x)) ((!use2 ?x ?y)))
   (:operator (!use ?x ?y ?z) () ((p ?x) (q ?y)) ((q ?y) (s ?z)))
   (:operator (!use2 ?x ?y) () ((p ?x)) ())))
(defproblem order-1 order ((p a) (p b) (q c) (q d) (r e) (r f)) ((pick)))
(defproblem order-2 order ((p a) (p b) (q c) (q d) (r e) (r f)) ((pick) (pick)))

;; ---- where do added atoms go; duplicate adds ----
(defdomain addorder
  ((:method (scan) ((f ?x)) ((!note ?x)))
   (:method (go) () ((!make) (scan)))
   (:method (bumpgo) () ((!bump) (scan)))
   (:operator (!make) () () ((f 1) (f 2) (f 3)))
   (:operator (!bump) () ((f 0)) ((f 0)))
   (:operator (!note ?x) () () ((seen ?x)))))
(defproblem add-1 addorder ((f 0) (f 2)) ((go)))
(defproblem add-2 addorder ((f 0) (f 2)) ((bumpgo)))

;; ---- SHOP3's own ordering example: loaded from the clone by run_cases.lisp (domain AB, p1-p3) ----

;; ---- nested networks, methods inside unordered lists ----
(defdomain nested
  ((:method (top) () (:ordered (:unordered (m1) (m2)) (!e)))
   (:method (m1) () ((!a) (!b)))
   (:method (m2) () (:unordered (!c) (!d)))
   (:method (m2) () ((!d) (!c)))
   (:operator (!a) () () ()) (:operator (!b) () () ()) (:operator (!c) () () ())
   (:operator (!d) () () ()) (:operator (!e) () () ())))
(defproblem nested-1 nested () ((top)))
(defproblem nested-2 nested () ((:unordered (m1) (!e))))

;; ---- a failing ready task: the other one is tried ----
(defdomain failing
  ((:method (top) () (:unordered (!p) (!q)))
   (:method (top2) () (:unordered (!p) (!q) (!r)))
   (:operator (!p) ((ok)) () ())
   (:operator (!q) () () ((ok)))
   (:operator (!r) ((ok)) () ((done)))))
(defproblem failing-1 failing () ((top)))
(defproblem failing-2 failing () ((top2)))

;; ---- empty method tails (SHOP3 inserts an internal no-op) ----
(defdomain empties
  ((:method (mid) () ())
   (:method (top) () ((!a) (mid) (!b)))
   (:method (top-end) () ((!a) (mid)))
   (:operator (!a) () () ()) (:operator (!b) () () ())))
(defproblem empties-1 empties () ((top)))
(defproblem empties-2 empties () ((top-end)))
(defproblem empties-3 empties () ((mid)))

;; ---- costs ----
(defdomain costs
  ((:method (go) () ((!cheap) (!dear)))
   (:operator (!cheap) () () () 2)
   (:operator (!dear) () () () 5.5)))
(defproblem costs-1 costs () ((go)))

;; ---- :immediate ----
(defdomain imm
  ((:method (top) () (:unordered (a) (b) (c)))
   (:method (a) () ((!a1) (!a2)))
   (:method (b) () ((:immediate !b1) (!b2)))
   (:method (c) () ((!c1)))
   (:operator (!a1) () () ()) (:operator (!a2) () () ())
   (:operator (!b1) () () ()) (:operator (!b2) () () ())
   (:operator (!c1) () () ())))
(defproblem imm-1 imm () ((top)))

;; ---- protections ----
(defdomain prot
  ((:method (guarded) () ((!protect-x) (!use) (!release-x) (!spoil)))
   (:method (violated) () ((!protect-x) (!spoil) (!release-x)))
   (:method (violated-or-not) () ((!protect-x) (!spoil))
                              () ((!protect-x) (!release-x) (!spoil)))
   (:method (negguard) () ((!protect-not-x) (!make-x)))
   (:method (negrelease) () ((!protect-not-x) (!release-not-x) (!make-x)))
   (:method (double) () ((!protect-x) (!protect-x) (!release-x) (!spoil)))
   (:operator (!protect-x) ((x)) () ((:protection (x))))
   (:operator (!release-x) () ((:protection (x))) ())
   (:operator (!protect-not-x) ((not (x))) () ((:protection (not (x)))))
   (:operator (!release-not-x) () ((:protection (not (x)))) ())
   (:operator (!use) () () ((used)))
   (:operator (!spoil) () ((x)) ())
   (:operator (!make-x) () () ((x)))))
(defproblem prot-1 prot ((x)) ((guarded)))
(defproblem prot-2 prot ((x)) ((violated)))
(defproblem prot-3 prot ((x)) ((violated-or-not)))
(defproblem prot-4 prot () ((negguard)))
(defproblem prot-5 prot () ((negrelease)))
(defproblem prot-6 prot ((x)) ((double)))

;; ---- logical expressions in preconditions ----
(defdomain logic
  ((:method (t-or) (or (a ?x) (b ?x)) ((!n ?x)))
   (:method (t-and-not) (and (a ?x) (not (b ?x))) ((!n ?x)))
   (:method (t-forall) (forall (?y) ((c ?y)) ((d ?y))) ((!ok)))
   (:method (t-forall-pick) (and (a ?x) (forall (?y) ((c ?y)) ((d ?y)))) ((!n ?x)))
   (:method (t-imply) (imply ((c ?y)) ((d ?y))) ((!ok)))
   (:operator (!n ?x) () () ())
   (:operator (!ok) () () ())))
(defproblem logic-or logic ((a 1) (b 1) (b 2) (a 3)) ((t-or)))
(defproblem logic-not logic ((a 1) (a 2) (b 1)) ((t-and-not)))
(defproblem logic-forall-yes logic ((c 1) (c 2) (d 1) (d 2) (d 3)) ((t-forall)))
(defproblem logic-forall-no logic ((c 1) (c 2) (d 1)) ((t-forall)))
(defproblem logic-forall-empty logic ((d 1)) ((t-forall)))
(defproblem logic-forall-pick logic ((a 5) (a 4) (c 1) (d 1)) ((t-forall-pick)))

;; ---- two equal tasks in different places of the network (SHOP3 finds a task by content) ----
(defdomain dup
  ((:method (top) () (:unordered (:ordered (!a) (!b)) (:ordered (!a) (!c))))
   (:operator (!a) () () ()) (:operator (!b) () () ()) (:operator (!c) () () ())))
(defproblem dup-1 dup () ((top)))

(defdomain dup2
  ((:method (top) () (:unordered (:ordered (!z) (!a) (!b)) (:ordered (!a) (!c))))
   (:operator (!z) () () ()) (:operator (!a) () () ()) (:operator (!b) () () ()) (:operator (!c) () () ())))
(defproblem dup2-1 dup2 () ((top)))
