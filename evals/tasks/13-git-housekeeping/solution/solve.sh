printf '*.log\n__pycache__/\n' > .gitignore
git rm -r -q --cached debug.log __pycache__
git add .gitignore
git commit -q -m "chore: ignore logs and bytecode"
