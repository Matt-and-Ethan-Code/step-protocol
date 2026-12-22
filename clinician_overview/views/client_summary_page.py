from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, Http404
from django.shortcuts import render
from typing import Any, TypedDict, cast
from datetime import datetime
from django.utils import timezone
from clinician_overview.models import AccessGrant, Client
from clinician_overview.scoring.dass21 import Dass21Score
from clinician_overview.scoring.dest import DesTScore
from clinician_overview.scoring.gse import GSEScore
from clinician_overview.scoring.itq_dichotomous import ItqDichotomousScore
from clinician_overview.scoring.pcl5_diagnostic import Pcl5Score
from clinician_overview.util import client as clientm
from django.contrib.auth.models import User
import clinician_overview.util.access as access
from clinician_overview.util.score_questionnaire_response import score_questionnaire_response
from initial_screening.decorators.clinician_decorator import clinician_required
from initial_screening.models import QuestionnaireResponse, FormMembership, ResponseItem, Question
import calendar
from django.contrib.auth.decorators import login_required
from clinician_overview.util.print import render_to_pdf
from django.db.models import OuterRef, Subquery


import clinician_overview.util.get_client_information as get_client_information
from clinician_overview.util.get_client_information import ViewClientInfo

class SubmissionSummary(TypedDict):
    id: int
    form: str
    submission_date: datetime 
    results: str
    scheduled_deletion: datetime

@clinician_required
@login_required
def print_client_summary(request: HttpRequest) -> HttpResponse:
  try:
      ids = list(dict.fromkeys(int(i) for i in request.GET.getlist("id")))  # dedupe, keep order
  except ValueError:
      return HttpResponseBadRequest("Invalid client id")
  if not ids:
      return HttpResponseBadRequest("No clients selected")

  
  by_id = Client.objects.in_bulk(ids)
  if len(by_id) != len(ids):
      raise Http404("One or more questionnaire responses not found")
  clients:list[Client] = [by_id[i] for i in ids]  # preserve requested order

  context = make_multi_client_context(clients)
  wrapped_context = {"clients": context}
  response = render_to_pdf(request, 'clinician_overview/client_print_summary.html', context=wrapped_context, filename=f"clients.pdf")

  #response = render(request, 'clinician_overview/client_print_summary.html', context=wrapped_context)
  return response

@clinician_required
@login_required
def client_summary_page(request: HttpRequest, client_id: str) -> HttpResponse:
  clinician: User = cast(User, request.user)
  client: Client | None = clientm.find(client_id, clinician)
  if not client:
    return render(request, 'clinician_overview/client_not_found.html', { "client_id": client_id })

  access_grant = access.has_access(client)
  
  ctx = make_context(client, access_grant)
  return render(request, 'clinician_overview/client_summary_page.html', context=ctx)

def get_form_completion_date_for_client(client_id: Client, form_id: int)  -> datetime | None:
  last_questionnaire = FormMembership.objects.filter(form_id=form_id).order_by("order").last()
  if last_questionnaire:
    last_response = QuestionnaireResponse.objects.filter(user_identifier=client_id, form_id=form_id, questionnaire_id=last_questionnaire.questionnaire.id).order_by("submitted_at").last()

    if last_response:
      return last_response.submitted_at
    
def create_questionnaire_result_string(result: DesTScore | ItqDichotomousScore | Pcl5Score | Dass21Score | GSEScore) -> str:
  elevated_string = "Elevated - Priority Review"
  routine_string = "Within Range - Routine Review"
  if isinstance(result, DesTScore):
    return elevated_string if result.significant else routine_string
  elif isinstance(result, ItqDichotomousScore):
    return routine_string if result.diagnosis == "none" else elevated_string
  elif isinstance(result, Pcl5Score):
    return elevated_string if result.ptsd_indicated else routine_string
  elif isinstance(result, Dass21Score):
    return elevated_string if result.total >= 60 or result.depression >= 21 else routine_string
  else:
    # GSE
    return routine_string
  
  
def make_context(client: Client, access_grant: AccessGrant | None) -> dict[str, Any]:
  try:
    client_basic_information: ViewClientInfo = get_client_information.get_client_information(client)

    unique_form_names: list[str] = []

    if access_grant:
      access_renewed_date = access_grant.created_at
      access_expiry_date = access.has_access_until(client)
      access_status = "Expiring Soon" if access_expiry_date and access_expiry_date > timezone.now() else "Expired"
    else:
      access_renewed_date = None
      access_expiry_date = None
      access_status = "No Access"

    initial_screening_questionnaire_id = 3

    submissions = QuestionnaireResponse.objects.filter(user_identifier = client, form__in=[3, 4, 1])#.exclude( questionnaire_id=initial_screening_questionnaire_id)

    formatted_submissions: list[SubmissionSummary] = []
    for sub in submissions:
      form_name = f"{sub.form.name}: {sub.questionnaire.name}"

      # calculate deletion date -- 6 months after the submitted date
      deletion_month = sub.submitted_at.month - 1 + 6 
      deletion_year = sub.submitted_at.year + deletion_month // 12 
      deletion_month = deletion_month % 12 + 1
      deletion_day = min(sub.submitted_at.day, calendar.monthrange(deletion_year, deletion_month)[1])

      responses = ResponseItem.objects.filter(response=sub)
      score: DesTScore | ItqDichotomousScore | Pcl5Score | Dass21Score | GSEScore | None = score_questionnaire_response(responses, sub.questionnaire.name)

      if not sub.questionnaire.omit_notifications:
        formatted_submissions.append({
          "id": sub.pk,
          "form": form_name, 
          "submission_date": sub.submitted_at, 
          "results": create_questionnaire_result_string(score) if score else "",
          "scheduled_deletion": sub.submitted_at.replace(year = deletion_year, month=deletion_month, day=deletion_day)
        })

      for sub in formatted_submissions:
        if sub['form'] not in unique_form_names:
          unique_form_names.append(sub['form'])


    return {
        'nav_section': 'clients',
        'client_id': client.client_id, 
        'client_tags': client_basic_information.tags, 
        'screening': client_basic_information.screening_date, 
        'pre_intervention_measures': client_basic_information.pre_intervention_measures_date, 
        'post_intervention_measures': client_basic_information.post_intervention_measures_date, 
        'feedback_form':client_basic_information.feedback_form_date, 
        'access_renewed_date': access_renewed_date, 
        'access_expiry_date': access_expiry_date, 
        'access_status': access_status,
        'submissions': formatted_submissions, 
        'form_submissions_filter_options': unique_form_names
      }
  except Client.DoesNotExist:
    return {
      'nav_section': 'clients',
      'client_id': "", 
      'client_tags': [], 
      'screening': None, 
      'pre_intervention_measures': None, 
      'post_intervention_measures': None, 
      'feedback_form': None, 
      'access_renewed_date': None, 
      'access_expiry_date': None, 
      'access_status': "Client Not Found",
      'submissions': [], 
      'form_submissions_filter_options': []
    }

def make_print_context(client: Client) -> dict[str, Any]:
  try:
    client_basic_information: ViewClientInfo = get_client_information.get_client_information(client)

    latest_itq = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=2).order_by("-submitted_at").first()
    itq_diagnosis = "N/A"
    if latest_itq:
      itq_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_itq), latest_itq.questionnaire.name)
      if itq_score and  isinstance(itq_score, ItqDichotomousScore):
        itq_diagnosis = itq_score.diagnosis

    latest_dest = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=1).order_by("-submitted_at").first()
    dest_value = "N/A"
    if latest_dest:
      dest_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_dest), latest_dest.questionnaire.name)
      if dest_score and isinstance(dest_score, DesTScore):
        dest_value = str(dest_score.score)

    latest_pre_pcl5 = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=4, form=3).order_by("-submitted_at").first()
    pre_pcl5_value = "N/A"
    pre_pcl5_text = "N/A"
    if latest_pre_pcl5:
      pre_pcl5_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_pre_pcl5), latest_pre_pcl5.questionnaire.name)
      if pre_pcl5_score and isinstance(pre_pcl5_score, Pcl5Score):
        pre_pcl5_value = str(pre_pcl5_score.score)
        pre_pcl5_text = "Scores are below the clinically significant threshold." if not pre_pcl5_score.ptsd_indicated else "Scores are above the clinically significant threshold."

    latest_pre_gse = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=6, form=3).order_by("-submitted_at").first()
    pre_gse_value = "N/A"
    pre_gse_text = "No interpretation"
    if latest_pre_gse:
      pre_gse_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_pre_gse), latest_pre_gse.questionnaire.name)
      if pre_gse_score and isinstance(pre_gse_score, GSEScore):
        pre_gse_value = str(pre_gse_score.score)

    latest_pre_dass21 = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=5, form=3).order_by("-submitted_at").first()
    pre_dass21_value = "N/A"
    pre_dass21_text = "No interpretation"
    pre_dass21_depression = "N/A"
    pre_dass21_depression_text = "N/A"
    pre_dass21_anxiety = "N/A"
    pre_dass21_anxiety_text = "N/A"
    pre_dass21_stress = "N/A"
    pre_dass21_stress_text = "N/A"
    if latest_pre_dass21:
      pre_dass21_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_pre_dass21), latest_pre_dass21.questionnaire.name)
      if pre_dass21_score and isinstance(pre_dass21_score, Dass21Score):
        pre_dass21_value = str(pre_dass21_score.total)
        pre_dass21_anxiety = str(pre_dass21_score.anxiety)
        pre_dass21_depression = str(pre_dass21_score.depression)
        pre_dass21_stress = str(pre_dass21_score.stress)

        pre_dass21_anxiety_text = pre_dass21_score.anxiety_severity
        pre_dass21_depression_text = pre_dass21_score.depression_severity
        pre_dass21_stress_text = pre_dass21_score.stress_severity

    latest_post_pcl5 = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=4, form=4).order_by("-submitted_at").first()
    post_pcl5_value = "N/A"
    post_pcl5_text = "N/A"
    if latest_post_pcl5:
      post_pcl5_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_post_pcl5), latest_post_pcl5.questionnaire.name)
      if post_pcl5_score and isinstance(post_pcl5_score, Pcl5Score):
        post_pcl5_value = str(post_pcl5_score.score)
        post_pcl5_text = "Scores are below the clinically significant threshold." if not post_pcl5_score.ptsd_indicated else "Scores are above the clinically significant threshold."

    latest_post_gse = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=6, form=4).order_by("-submitted_at").first()
    post_gse_value = "N/A"
    post_gse_text = "No interpretation"
    if latest_post_gse: 
      post_gse_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_post_gse), latest_post_gse.questionnaire.name)
      if post_gse_score and isinstance(post_gse_score, GSEScore):
        post_gse_value = str(post_gse_score.score)

    
    latest_post_dass21 = QuestionnaireResponse.objects.filter(user_identifier = client, questionnaire=5, form=4).order_by("-submitted_at").first()
    post_dass21_value = "N/A"
    post_dass21_text = "No interpretation"
    post_dass21_depression = "N/A"
    post_dass21_depression_text = "N/A"
    post_dass21_anxiety = "N/A"
    post_dass21_anxiety_text = "N/A"
    post_dass21_stress = "N/A"
    post_dass21_stress_text = "N/A"
    if latest_post_dass21:
      post_dass21_score = score_questionnaire_response(ResponseItem.objects.filter(response=latest_post_dass21), latest_post_dass21.questionnaire.name)
      if post_dass21_score and isinstance(post_dass21_score, Dass21Score):
        post_dass21_value = str(post_dass21_score.total)
        post_dass21_anxiety = str(post_dass21_score.anxiety)
        post_dass21_depression = str(post_dass21_score.depression)
        post_dass21_stress = str(post_dass21_score.stress)

        post_dass21_anxiety_text = post_dass21_score.anxiety_severity
        post_dass21_depression_text = post_dass21_score.depression_severity
        post_dass21_stress_text = post_dass21_score.stress_severity

    feedback_form_questions = questions = (
        Question.objects
        .filter(question_block__questionnaire__formmembership__form_id=6)
        .exclude(question_type__in=["info", "file"])
        .exclude(is_provider_question=True)
        .exclude(is_client_id_question=True)
        .distinct()
      )

    latest_response = (
        QuestionnaireResponse.objects
        .filter(
            form_id=6,
            user_identifier=client,
            questionnaire_id=OuterRef("response__questionnaire_id"),
        )
        .order_by("-submitted_at", "-id")
        .values("id")[:1]
    )

    response_items = (
        ResponseItem.objects
        .filter(
            response__form_id=6,
            response__user_identifier=client,
            question__in=feedback_form_questions,
        )
        .filter(response_id=Subquery(latest_response))
        .select_related("question", "response")
    )

    return {
        'client_id': client.client_id, 
        "itq_text": itq_diagnosis,
        "dest_value": dest_value,
        "pre_pcl5_value": pre_pcl5_value, 
        "pre_pcl5_text": pre_pcl5_text, 
        "pre_gse_value": pre_gse_value, 
        "pre_gse_text": pre_gse_text, 
        "pre_dass21_value": pre_dass21_value, 
        "pre_dass21_text": pre_dass21_text, 
        "pre_depression_value": pre_dass21_depression, 
        "pre_depression_text": pre_dass21_depression_text, 
        "pre_anxiety_value": pre_dass21_anxiety, 
        "pre_anxiety_text": pre_dass21_anxiety_text, 
        "pre_stress_value": pre_dass21_stress, 
        "pre_stress_text": pre_dass21_stress_text,
        "post_pcl5_value": post_pcl5_value, 
        "post_pcl5_text": post_pcl5_text, 
        "post_gse_value": post_gse_value, 
        "post_gse_text": post_gse_text, 
        "post_dass21_value": post_dass21_value, 
        "post_dass21_text": post_dass21_text, 
        "post_depression_value": post_dass21_depression, 
        "post_depression_text": post_dass21_depression_text, 
        "post_anxiety_value": post_dass21_anxiety, 
        "post_anxiety_text": post_dass21_anxiety_text, 
        "post_stress_value": post_dass21_stress, 
        "post_stress_text": post_dass21_stress_text, 
        "feedback_response_items": list(response_items)
      }
  except Client.DoesNotExist:
    return {
      'client_id': "", 
      "itq_text": "",
      "dest_value": "",
      "pre_pcl5_value": "", 
      "pre_pcl5_text": "", 
      "pre_gse_value": "", 
      "pre_gse_text": "", 
      "pre_dass21_value": "", 
      "pre_dass21_text": "", 
      "pre_depression_value": "", 
      "pre_depression_text": "", 
      "pre_anxiety_value": "", 
      "pre_anxiety_text": "", 
      "pre_stress_value": "", 
      "pre_stress_text": "",
      "post_pcl5_value": "", 
      "post_pcl5_text": "", 
      "post_gse_value": "", 
      "post_gse_text": "", 
      "post_dass21_value": "", 
      "post_dass21_text": "", 
      "post_depression_value": "", 
      "post_depression_text": "", 
      "post_anxiety_value": "", 
      "post_anxiety_text": "", 
      "post_stress_value": "", 
      "post_stress_text": "", 
      "feedback_response_items": []
    }


def make_multi_client_context(clients: list[Client]) -> list[dict[str, Any]]:
  result = []
  for client in clients:
    this_client_summary = make_print_context(client)
    result.append(this_client_summary)

  return result