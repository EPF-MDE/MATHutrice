# MATHutrice

Requires the Python version in `.python-version`. From the repository root:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

In `.env`, set `LLM_API_KEY`. Then start the application and open
<http://localhost:8000/dev/login>:

```sh
cd generator_test
uvicorn app:app --port 8000
```

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
# feature/home-page - Student's Home Page Interface 

## Context
MATHutrice is an educational tutor powered by an LLM to support first-year students in learning mathematical tools.
To make this system usable, we need a clear and intuitive interface where students can navigate between notions and access training.

## Why :
A good learning experience depends on how content is presented.
We want to:
 - provide a simple and structured navigation
 - give visibility on student progression
 - make access to practice fast and engaging

## Solution 
This branch focuses on front-end development and experimentation:
- a home page (after authentication, to be implemented)
- a module page (e.g. Trigonometry) displaying:
  - a short description of the notion
  - a global progression bar
  - evaluated skills (based on Moodle/EPF)
  - a quick access training button (“M'entraîner”)
  - progression by subthemes
 This is a visual mockup for the home page :
<img width="934" height="522" alt="image" src="https://github.com/user-attachments/assets/faa9c372-129c-4414-9160-f5f263b10f12" />
=======
# MATHutrice
=======
# MATHutrice - front-end branch
>>>>>>> 9d42531 (Revise README for front-end branch details)
Development of an educational tutor based on an LLM to support first-year students in learning mathematical tools.

This branch is used to develop the front-end by testing diverse solutions. For now, worked-on pages are the first home page and the second module page. The user lands on the home page after authentification (taht will be coded in the future) and clicks on a module, for example "Trigonométrie" that opens a second page where we can see a short description alongs with the global progression bar of the module and the skills evaluated in EPF (those in Moodle), followed by a quick access to training via a button "M'entraîner". Finally we can see a section of progression by subthemes displaying progression specific to each subthemes mentionned in generated exercises.
>>>>>>> 428b8a6 (Update README with front-end development details)
=======
# feature/home-page - Student's Home Page Interface 

## Context
MATHutrice is an educational tutor powered by an LLM to support first-year students in learning mathematical tools.
To make this system usable, we need a clear and intuitive interface where students can navigate between notions and access training.

## Why :
A good learning experience depends on how content is presented.
We want to:
 - provide a simple and structured navigation
 - give visibility on student progression
 - make access to practice fast and engaging

## Solution 
This branch focuses on front-end development and experimentation:
- a home page (after authentication, to be implemented)
- a module page (e.g. Trigonometry) displaying:
  - a short description of the notion
  - a global progression bar
  - evaluated skills (based on Moodle/EPF)
  - a quick access training button (“M'entraîner”)
  - progression by subthemes
>>>>>>> 91548bc (Update README.md)
 This is a visual mockup for the home page :
<img width="934" height="522" alt="image" src="https://github.com/user-attachments/assets/faa9c372-129c-4414-9160-f5f263b10f12" />
