def identifier_face_pose(pose):
    if pose.face_id:
        support = pose.face.support
        return ('support', support.pk), f'{support.code} · {support.nom}', f'Face {pose.face.label}'
    reference, _, face = (pose.reference_confrere or '').partition(':')
    emplacement = pose.emplacement.rsplit(' — Face ', 1)[0] if face else pose.emplacement
    return ('confrere', reference or pose.pk), emplacement, f'Face {face}' if face else 'Preuve'
