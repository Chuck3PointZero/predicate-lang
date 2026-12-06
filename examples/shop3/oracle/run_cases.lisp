;;; Driver written for this port: runs the stage 2 cases on real SHOP3 and prints one block per case.
;;;   sbcl --noinform --non-interactive --load run_cases.lisp > cases-4.3.1.txt
(require :asdf)
(asdf:initialize-source-registry
 '(:source-registry (:tree "/home/user/lisp/") (:tree "/home/user/shop-planner/shop3/") :inherit-configuration))
(handler-bind ((warning #'muffle-warning)) (asdf:load-system :shop3))
(in-package :shop-user)
(setf shop:*define-silently* t *print-pretty* nil)
(defparameter *here* (directory-namestring *load-truename*))
(let ((*standard-output* (make-broadcast-stream)))
  (load (merge-pathnames "cases.lisp" *here*))
  (load "/home/user/shop-planner/shop3/shop3/examples/toy/ordering-example.lisp")
  (load "/home/user/shop-planner/shop3/shop3/examples/toy/test-immediate.lisp"))

(defun fmt-plan (p)
  (let ((ops (loop for (op cost) on p by #'cddr
                   unless (internal-operator-p (first op)) collect op))
        (cost (loop for (op cost) on p by #'cddr sum cost)))
    (format nil "~a | ~{~(~{~a~^ ~}~)~^ ; ~}" cost ops)))

(defun totals-row (text)
  "The numbers row under SHOP3's Totals header: plans mincost maxcost expansions inferences."
  (let* ((i (search "Totals:" text)))
    (if (not i) "none"
        (let* ((j (position #\Newline text :start i))
               (k (position #\Newline text :start (1+ j))))
          (string-trim " " (subseq text (1+ j) k))))))

(defun run-case (name &key (which :all) limit (label name))
  (let ((out (make-string-output-stream)) plans (err nil))
    (handler-case
        (let ((*standard-output* out))
          (setf plans (if limit
                          (find-plans name :which which :plan-num-limit limit :verbose :stats)
                          (find-plans name :which which :verbose :stats))))
      (error (e) (setf err (substitute #\Space #\Newline (princ-to-string e)))))
    (format t "CASE ~(~a~) ~(~a~) ~a~%" label which (or limit "-"))
    (if err
        (format t "ERROR ~a~%" err)
        (progn
          (format t "STATS ~a~%" (totals-row (get-output-stream-string out)))
          (format t "PLANS ~a~%" (length plans))
          (dolist (p plans) (format t "PLAN ~a~%" (fmt-plan p)))))))

(defparameter *cases* '(order-1 order-2 add-1 add-2 p1 p2 p3 nested-1 nested-2 failing-1 failing-2
             empties-1 empties-2 empties-3 costs-1 imm-1 test-immediate test-immediate-2
             prot-1 prot-2 prot-3 prot-4 prot-5 prot-6
             dup-1 dup2-1 logic-or logic-not logic-forall-yes logic-forall-no logic-forall-empty logic-forall-pick))
(dolist (c *cases*)
  (run-case c :which :all)
  (run-case c :which :first))
;; test-force-immediate.lisp redefines the problem name TEST-IMMEDIATE and the current domain, so it
;; runs last and is reported as FORCE-IMMEDIATE.
(let ((*standard-output* (make-broadcast-stream)))
  (load "/home/user/shop-planner/shop3/shop3/examples/toy/test-force-immediate.lisp"))
(run-case 'test-immediate :which :all :label 'force-immediate)
(run-case 'test-immediate :which :first :label 'force-immediate)

;; SHOP3's :sort-by and unbound-variable examples; both define a domain AB and problems P1.., so
;; they run after everything else and their cases get a prefix.
;; the file's own find-plans calls for p4 (and p5) signal an error in 4.3.1, after all definitions
(let ((*standard-output* (make-broadcast-stream)))
  (handler-case (load "/home/user/shop-planner/shop3/shop3/examples/toy/sort-example.lisp")
    (error () nil)))
(dolist (c '(p1 p2 p2-reverse p3 p4 p5))
  (let ((label (intern (format nil "SORT-~a" c))))
    (run-case c :which :all :label label)
    (run-case c :which :first :label label)))
(let ((*standard-output* (make-broadcast-stream)))
  (load "/home/user/shop-planner/shop3/shop3/examples/toy/unbound-example.lisp"))
(run-case 'p1 :which :all :label 'unbound-1)
(run-case 'p1 :which :first :label 'unbound-1)
