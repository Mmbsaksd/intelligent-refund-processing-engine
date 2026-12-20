# intelligent-refund-processing-engine

## Backend quick start

For architecture, roles, workflow, data loading, and operational limitations, see [the backend implementation guide](docs/backend_implementation.md).

The backend lives in `src/api`. Install its dependencies, set a local JWT secret and demo password, then start the app from the repository root:

```powershell
python -m pip install -r src/api/requirements.txt
$env:JWT_SECRET = "replace-with-a-long-random-secret"
$env:DEMO_PASSWORD = "choose-a-local-demo-password"
python -m uvicorn --app-dir src/api main:app --reload
```

Startup initializes SQLite in WAL mode, creates the schema, and seeds the six demo roles plus a demo customer/payment. Use the `DEMO_PASSWORD` value for all seeded accounts. For local Excel imports, run `python -m scripts.load_data --workbook <path>` from `src/api`; sheets named `customers` and `payments` must use the exact column names in the database schema.

To load the supplied synthetic dataset into the configured SQLite database, run from `src/api`:

```powershell
python -m scripts.load_data --sample-dir ..\..\sample
```

This imports payment and derived customer records and stores the companion decision examples in `synthetic_test_cases` (not as live refund cases). Missing purpose and beneficiary values remain explicitly missing; missing USD FX rates default to 1, while other missing rates are derived from the supplied USD equivalent. Because the source has no origin-country or KYC fields, origin is set to `US` and synthetic customer profiles use `PENDING` KYC. Conflicting customer segments use a deterministic majority; sanctions, fraud, and legal-freeze indicators are conservatively aggregated.

The AI agent can use `tools.backend_tools.backend_tools` for customer/payment lookup, evidence checks, case creation, guardrail validation, and decision proposals. Refund execution and human approvals remain restricted to authorized staff; the agent has no payout tool.

Run backend tests from the repository root with `python -m pytest -q`.


## Getting started

To make it easy for you to get started with GitLab, here's a list of recommended next steps.

Already a pro? Just edit this README.md and make it your own. Want to make it easy? [Use the template at the bottom](#editing-this-readme)!

## Add your files

* [Create](https://docs.gitlab.com/user/project/repository/web_editor/#create-a-file) or [upload](https://docs.gitlab.com/user/project/repository/web_editor/#upload-a-file) files
* [Add files using the command line](https://docs.gitlab.com/topics/git/add_files/#add-files-to-a-git-repository) or push an existing Git repository with the following command:

```
cd existing_repo
git remote add origin http://172.16.238.105:9090/hackathon-2026/advitiya/intelligent-refund-processing-engine.git
git branch -M main
git push -uf origin main
```

## Integrate with your tools

* [Set up project integrations](http://172.16.238.105:9090/hackathon-2026/advitiya/intelligent-refund-processing-engine/-/settings/integrations)

## Collaborate with your team

* [Invite team members and collaborators](https://docs.gitlab.com/user/project/members/)
* [Create a new merge request](https://docs.gitlab.com/user/project/merge_requests/creating_merge_requests/)
* [Automatically close issues from merge requests](https://docs.gitlab.com/user/project/issues/managing_issues/#closing-issues-automatically)
* [Enable merge request approvals](https://docs.gitlab.com/user/project/merge_requests/approvals/)
* [Set auto-merge](https://docs.gitlab.com/user/project/merge_requests/auto_merge/)

## Test and Deploy

Use the built-in continuous integration in GitLab.

* [Get started with GitLab CI/CD](https://docs.gitlab.com/ci/quick_start/)
* [Analyze your code for known vulnerabilities with Static Application Security Testing (SAST)](https://docs.gitlab.com/user/application_security/sast/)
* [Deploy to Kubernetes, Amazon EC2, or Amazon ECS using Auto Deploy](https://docs.gitlab.com/topics/autodevops/requirements/)
* [Use pull-based deployments for improved Kubernetes management](https://docs.gitlab.com/user/clusters/agent/)
* [Set up protected environments](https://docs.gitlab.com/ci/environments/protected_environments/)

***

# Editing this README

When you're ready to make this README your own, just edit this file and use the handy template below (or feel free to structure it however you want - this is just a starting point!). Thanks to [makeareadme.com](https://www.makeareadme.com/) for this template.

## Suggestions for a good README

Every project is different, so consider which of these sections apply to yours. The sections used in the template are suggestions for most open source projects. Also keep in mind that while a README can be too long and detailed, too long is better than too short. If you think your README is too long, consider utilizing another form of documentation rather than cutting out information.

## Name
Choose a self-explaining name for your project.

## Description
Let people know what your project can do specifically. Provide context and add a link to any reference visitors might be unfamiliar with. A list of Features or a Background subsection can also be added here. If there are alternatives to your project, this is a good place to list differentiating factors.

## Badges
On some READMEs, you may see small images that convey metadata, such as whether or not all the tests are passing for the project. You can use Shields to add some to your README. Many services also have instructions for adding a badge.

## Visuals
Depending on what you are making, it can be a good idea to include screenshots or even a video (you'll frequently see GIFs rather than actual videos). Tools like ttygif can help, but check out Asciinema for a more sophisticated method.

## Installation
Within a particular ecosystem, there may be a common way of installing things, such as using Yarn, NuGet, or Homebrew. However, consider the possibility that whoever is reading your README is a novice and would like more guidance. Listing specific steps helps remove ambiguity and gets people to using your project as quickly as possible. If it only runs in a specific context like a particular programming language version or operating system or has dependencies that have to be installed manually, also add a Requirements subsection.

## Usage
Use examples liberally, and show the expected output if you can. It's helpful to have inline the smallest example of usage that you can demonstrate, while providing links to more sophisticated examples if they are too long to reasonably include in the README.

## Support
Tell people where they can go to for help. It can be any combination of an issue tracker, a chat room, an email address, etc.

## Roadmap
If you have ideas for releases in the future, it is a good idea to list them in the README.

## Contributing
State if you are open to contributions and what your requirements are for accepting them.

For people who want to make changes to your project, it's helpful to have some documentation on how to get started. Perhaps there is a script that they should run or some environment variables that they need to set. Make these steps explicit. These instructions could also be useful to your future self.

You can also document commands to lint the code or run tests. These steps help to ensure high code quality and reduce the likelihood that the changes inadvertently break something. Having instructions for running tests is especially helpful if it requires external setup, such as starting a Selenium server for testing in a browser.

## Authors and acknowledgment
Show your appreciation to those who have contributed to the project.

## License
For open source projects, say how it is licensed.

## Project status
If you have run out of energy or time for your project, put a note at the top of the README saying that development has slowed down or stopped completely. Someone may choose to fork your project or volunteer to step in as a maintainer or owner, allowing your project to keep going. You can also make an explicit request for maintainers.
