from django.db.models import QuerySet, F
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, Http404
from django.shortcuts import render, get_object_or_404
from typing import Any
from clinician_overview.util import score_questionnaire_response
from clinician_overview.util.print import render_to_pdf
from clinician_overview.views import metrics_display_string
from initial_screening.models import QuestionnaireResponse, ResponseItem
from initial_screening.decorators import clinician_required
from clinician_overview.scoring import *
from django.contrib.auth.decorators import login_required

@clinician_required
def print_questionnaire_response(request: HttpRequest, client_id:str) -> HttpResponse:
  try:
      ids = list(dict.fromkeys(int(i) for i in request.GET.getlist("id")))  # dedupe, keep order
  except ValueError:
      return HttpResponseBadRequest("Invalid questionnaire response id")
  if not ids:
      return HttpResponseBadRequest("No questionnaire responses selected")

  
  by_id = QuestionnaireResponse.objects.in_bulk(ids)
  if len(by_id) != len(ids):
      raise Http404("One or more questionnaire responses not found")
  questionnaire_responses = [by_id[i] for i in ids]  # preserve requested order

  context = multi_questionnaire_response_context(client_id, questionnaire_responses)
  response = render_to_pdf(request, 'clinician_overview/client_responses_table.html', context=context, filename=f"{client_id}.pdf")

  #return render(request, 'clinician_overview/client_responses_table.html', context=context)

  if response.status_code == 200:
      QuestionnaireResponse.objects.filter(id__in=ids).update(view_count=F("view_count") + 1)
  return response


@clinician_required
@login_required
def questionnaire_response_page(request: HttpRequest, client_id:str, questionnaire_response_id: str) -> HttpResponse:
  questionnaire_response = get_object_or_404(QuestionnaireResponse, id=questionnaire_response_id)
  try:
    context = multi_questionnaire_response_context(client_id, [questionnaire_response])
    return render(request, 'clinician_overview/client_response_page.html', context=context)
  finally:
    questionnaire_response.view_count += 1
    questionnaire_response.save()

def multi_questionnaire_response_context(client_id: str, questionnaire_response: list[QuestionnaireResponse]) -> dict[str, Any]: 
  submission_details = []
  for response in questionnaire_response:
    submitted_date = response.submitted_at
    questionnaire_title = response.questionnaire.name

    responseItems: QuerySet[ResponseItem] = ResponseItem.objects.filter(response = response.pk).order_by("question__order")

    questionnaire_explanation_content: str = ""
    questionnaire_score = score_questionnaire_response.score_questionnaire_response(responseItems, questionnaire_title)
    if "DES-T" in questionnaire_title and isinstance(questionnaire_score, DesTScore):
      questionnaire_explanation_content: str = metrics_display_string.render_dest(questionnaire_score)
    elif "ITQ" in questionnaire_title and isinstance(questionnaire_score, ItqDichotomousScore):
      questionnaire_explanation_content: str = metrics_display_string.render_itq(questionnaire_score)
    elif "PCL-5" in questionnaire_title and isinstance(questionnaire_score, Pcl5Score):
      questionnaire_explanation_content: str = metrics_display_string.render_pcl5(questionnaire_score)
    elif "DASS-21" in questionnaire_title and isinstance(questionnaire_score, Dass21Score):
      questionnaire_explanation_content: str = metrics_display_string.render_dass21(questionnaire_score)
    elif "GSE" in questionnaire_title and isinstance(questionnaire_score, GSEScore):
      questionnaire_explanation_content: str = metrics_display_string.render_gse(questionnaire_score)

    submission_details.append({
      "submitted_at": submitted_date, 
      "questionnaire_title": questionnaire_title, 
      "html_result_display": questionnaire_explanation_content, 
      "response_items": responseItems, 
      "questionnaire_response_id": response.pk
    })

  return {
      'nav_section': 'clients',
      'client_id': client_id, 
      "responses": submission_details
    }


def questionnaire_response_page_context(client_id: str, questionnaire_response: QuestionnaireResponse) -> dict[str, Any]:
  submitted_date = questionnaire_response.submitted_at
  questionnaire_title = questionnaire_response.questionnaire.name

  responseItems: QuerySet[ResponseItem] = ResponseItem.objects.filter(response = questionnaire_response).order_by("question__order")

  questionnaire_explanation_content: str = ""
  questionnaire_score = score_questionnaire_response.score_questionnaire_response(responseItems, questionnaire_title)
  if "DES-T" in questionnaire_title and isinstance(questionnaire_score, DesTScore):
    questionnaire_explanation_content: str = metrics_display_string.render_dest(questionnaire_score)
  elif "ITQ" in questionnaire_title and isinstance(questionnaire_score, ItqDichotomousScore):
    questionnaire_explanation_content: str = metrics_display_string.render_itq(questionnaire_score)
  elif "PCL-5" in questionnaire_title and isinstance(questionnaire_score, Pcl5Score):
    questionnaire_explanation_content: str = metrics_display_string.render_pcl5(questionnaire_score)
  elif "DASS-21" in questionnaire_title and isinstance(questionnaire_score, Dass21Score):
    questionnaire_explanation_content: str = metrics_display_string.render_dass21(questionnaire_score)
  elif "GSE" in questionnaire_title and isinstance(questionnaire_score, GSEScore):
    questionnaire_explanation_content: str = metrics_display_string.render_gse(questionnaire_score)

  return {
      'nav_section': 'clients',
      'client_id': client_id, 
      "submitted_at": submitted_date,
      "questionnaire_title": questionnaire_title, 
      "html_result_display": questionnaire_explanation_content, 
      "response_items": responseItems, 
      'questionnaire_response_id': questionnaire_response.pk
    }

